from re import search
from typing import Any, Optional, Literal
from maa.event_sink import NotificationType
from numpy import ndarray
from datetime import datetime, timedelta

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import (
    Context,
    ContextEventSink,
    JRecognitionType,
    Rect,
    TemplateMatchResult,
    OCRResult,
)
from maa.pipeline import JTemplateMatch, JOCR, JColorMatch

from agentlog import log
from direct import ocr
from params import parse_params
from rect import DEFAULT_HIT_BOX, toTuple

# 建造过的次数 本次任务+今日次数(启用每日一次时)
built_times: int = 0
# 总建造对象列表
_global_build_items: list["__BuildItem"] = []
# 动态建造对象列表，给 _get_build_items 惰性加载用
_build_items: list["__BuildItemNow"] = []


class __BuildItem:
    """
    建造对象 所有变量只与创建瞬间有关
    """

    def __init__(
        self,
        box: Rect,
        image: ndarray,
    ) -> None:
        """
        建造对象

        所有变量只与创建瞬间有关

        Args:
            box (Rect): 红叉 box
            image (ndarray): 当时图片
        """

        # 常量量
        self._box: Rect = box
        self._image: ndarray = image
        self._created_at: datetime = datetime.now()  # 创建时间戳
        # 惰性变量
        self._dolls_image: Optional[ndarray] = None
        self._time: Optional[tuple[int, int]] = None
        # 其他变量
        self.will_be_rewarded: bool = False  # 将被领取标志

    def __str__(self) -> str:
        return f"__BuildItem(id={id(self)}, created_at={self._created_at})"

    def __get_time(self, context: Context) -> tuple[int, int]:
        """
        获取缓存的图片中，耗时显示的数字

        Args:
            context (Context): 上下文

        Returns:
            tuple[int, int]: 返回 (分钟, 秒)

        Raises:
            ValueError:
                - OCR 失败
                - 正则提取时间失败
        """
        if self._time is not None:
            return self._time

        # OCR 和断言
        result = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR(
                [r"\d\d:\d\d"],
                roi=toTuple(self._box),
                roi_offset=(-628, 210, 60, 0),
                only_rec=True,
            ),
            self._image,
        )
        if result is None or not result.hit:
            log.debug(f"OCR 失败: {self._box}")
            raise ValueError(f"OCR 失败: {self._box}")

        # 提取时间
        assert type(result.best_result) == OCRResult
        m = search(r"(\d\d):(\d\d)", result.best_result.text)
        if m:
            self._time = (int(m.group(1)), int(m.group(2)))
            return self._time
        else:
            log.debug(f"正则提取时间失败: {result.best_result.text}")
            raise ValueError(f"正则提取时间失败: {result.best_result.text}")

    def __is_choose_build(self, context: Context) -> bool:
        """
        获取缓存的图片中，是否在选择建造数量

        Args:
            context (Context): 上下文

        Returns:
            bool: 是否在选择建造数量
        """
        result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(
                ["Factory/ChooseBuild/"],
                roi=toTuple(self._box),
                roi_offset=(-129, 170, 85, -15),
            ),
            self._image,
        )
        return result is not None and result.hit

    def __is_building(self, context: Context) -> bool:
        """
        获取缓存的图片中，是否建造中

        Args:
            context (Context): 上下文

        Returns:
            bool: 是否建造中
        """
        result = context.run_recognition_direct(
            JRecognitionType.ColorMatch,
            JColorMatch(
                lower=[[177, 93, 0]],
                upper=[[237, 155, 43]],
                roi=toTuple(self._box),
                roi_offset=(-105, 178, 42, -26),
            ),
            self._image,
        )
        return result is not None and result.hit

    def __get_dolls_image(self) -> ndarray:
        """
        获取 dolls 图片

        Returns:
            ndarray: dolls 图片
        """
        if self._dolls_image is not None:
            return self._dolls_image

        offset = (-1047, 186, 82, -33)
        box = self._box
        x = box[0] + offset[0]
        y = box[1] + offset[1]
        w = box[2] + offset[2]
        h = box[3] + offset[3]
        self._dolls_image = self._image[y : y + h, x : x + w]
        return self._dolls_image

    def is_same_to(self, context: Context, to: "__BuildItem") -> bool:
        """
        判断当前建造对象是否与给定的建造对象相同

        实际上是通过比较 dolls 图片来判断是否相同

        图片相似阈值为 0.8

        Args:
            to (__BuildItem): 待比较的建造对象

        Returns:
            bool: 是否相似
        """

        if not context.override_image("temp", self.__get_dolls_image()):
            log.warn(f"{self} 保存临时图片失败")
            return False

        same_d = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["temp"], threshold=[0.8]),
            to.__get_dolls_image(),
        )
        return same_d is not None and same_d.hit

    def get_state(
        self, context: Context
    ) -> Literal["busy", "rewardable", "unknown", "choose_build", "building"]:
        """
        与现在相比，获取建造对象状态

        Args:
            context (Context): 上下文

        Returns:
            Literal["busy", "rewardable", "unknown", "choose_build", "building"]: 建造对象的状态
                - busy: 正在建造中
                - rewardable: 可领取
                - unknown: 未知状态
                - choose_build: 处于选择建造数量
                - building: 正在建造中
        """
        time_ = self.__get_time(context)
        if time_ is None:
            return "unknown"
        elif datetime.now() < self._created_at + timedelta(
            minutes=time_[0], seconds=time_[1]
        ):
            return "busy"
        elif self.__is_building(context):
            return "building"
        elif self.__is_choose_build(context):
            return "choose_build"
        else:
            return "rewardable"


class __BuildItemNow(__BuildItem):
    """
    此刻图片中的建造对象

    通过红叉位置获取建造对象的 dolls 图片和耗时显示的数字
    """

    def __init__(self, box: Rect, image: ndarray) -> None:
        """
        Args:
            box (Rect): 红叉 box
            image (ndarray): 图片

        Raises:
            ValueError: 正则提取时间失败
        """

        super().__init__(
            box=box,
            image=image,
        )

    def __str__(self) -> str:
        return f"__BuildItemNow(id={id(self)}, box={self._box}, created_at={self._created_at})"

    @property
    def box(self):
        return self._box


def _get_build_items_now(context: Context, image: ndarray) -> list[__BuildItemNow]:
    """
    惰性返回建造对象列表，可能为空列表（没有红叉）

    根据当前页面红叉的位置，获取建造对象列表

    Args:
        context (Context): 上下文
        image (ndarray): 图片

    Returns:
        list[__BuildItem]: 建造对象列表
    """

    # 惰性返回
    if _build_items:
        return _build_items

    # 识别与校验
    result = context.run_recognition(
        entry="FactoryProbeRedCross",
        image=image,
    )
    if result is None or not result.hit:
        return []

    # 初始化 动态建造对象列表
    _build_items.clear()
    for i in result.filtered_results:
        assert type(i) == TemplateMatchResult
        box = i.box
        _build_items.append(__BuildItemNow(box=box, image=image))

    # 更新 全局建造对象列表
    for i in _build_items:
        if not any((j.is_same_to(context, i) for j in _global_build_items)):
            log.debug(f"添加全局建造对象: {i}")
            _global_build_items.append(i)

    # log
    log.debug("获取建造对象列表结束。" + ", ".join([f"{i}" for i in _build_items]))
    log.debug(
        "当前全局建造对象列表: " + ", ".join([f"{i}" for i in _global_build_items])
    )
    return _build_items


# ---------- sink ----------


# 注册 sink
# 每轮 FactoryBranchHome 都会清空动态建造对象列表，避免误操作
@AgentServer.context_sink()
class FactoryBranchHomeSink(ContextEventSink):
    def on_node_next_list(
        self,
        context: Context,
        noti_type: NotificationType,
        detail: ContextEventSink.NodeNextListDetail,
    ):
        if (
            detail.name == "FactoryBranchHome"
            and noti_type == NotificationType.Starting
        ):
            _build_items.clear()
            log.debug(f"{detail.name} 清空动态建造对象列表")


# ---------- reco ----------


# 是否可以领取
# 若时间归零，返回红叉位置
@AgentServer.custom_recognition("FactoryGetRewardReco")
class FactoryGetRewardReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        items = _get_build_items_now(context, argv.image)
        if not items:
            log.debug(f"{argv.node_name} 建造对象为空")
            return None

        # 找到第一个可领取的建造对象 无论是否被标记为将被领取（防止多次扫描）
        item = next((i for i in items if i.get_state(context) == "rewardable"), None)
        if item is None:
            log.debug(f"{argv.node_name} 没有找到可领取的建造对象")
            return None
        log.debug(f"{argv.node_name} 找到可领取的建造对象: {item}")

        # 给 FactoryGetRewardNextAct 用
        item.will_be_rewarded = True

        return item.box


# 选择建造角色
# 返回None或第一个可建造角色的选择区域
@AgentServer.custom_recognition("FactoryClickCharacterReco")
class FactoryClickCharacterReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> tuple[int, int, int, int] | None:
        # 常量
        node_name = argv.node_name
        PAGE = (235, 157, 140, 230)
        HORIZONTAL = 22 + PAGE[2]
        VERTICAL = 26 + PAGE[3]

        # 判断是否在选择界面
        result = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR(
                ["选择需要建造的"],
                roi=(184, 54, 351, 78),
                only_rec=True,
            ),
            argv.image,
        )
        if not result or not result.hit:
            log.debug(f"{node_name} 不在选择建造页面 不选择")
            return None

        # 遍历识别找到不处于正在建造的角色的box
        for i in range(2):
            for j in range(5):
                roi = (
                    PAGE[0] + HORIZONTAL * j,
                    PAGE[1] + VERTICAL * i,
                    PAGE[2],
                    PAGE[3],
                )
                result2 = context.run_recognition_direct(
                    JRecognitionType.TemplateMatch,
                    JTemplateMatch(["Factory/Busy.png"], roi=roi),
                    argv.image,
                )
                if not result2 or not result2.hit:
                    return roi
        else:
            log.warn(f"{node_name} 识别可选择角色失败")
            return None


# 是否结束
# 即：满足建造次数 或 全忙碌则结束
@AgentServer.custom_recognition("FactoryCheckTaskEndReco")
class FactoryCheckTaskEndReco(CustomRecognition):
    __max_build_times: Optional[int] = None

    def get_max_build_times(self, argv: CustomRecognition.AnalyzeArg) -> int:
        try:
            d = parse_params(argv.custom_recognition_param, "build_times")
            self.__max_build_times = d["build_times"]
            assert type(self.__max_build_times) == int and self.__max_build_times > 0
        except Exception as e:
            log.warn(f"{argv.node_name} 解析参数失败: {e!r}")
            self.__max_build_times = 3
        return self.__max_build_times

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 获取建造次数
        max_build_times = self.get_max_build_times(argv)

        # 满足建造次数 结束
        if built_times >= max_build_times:
            log.info("达到建造次数，任务结束")
            return DEFAULT_HIT_BOX

        # 全部忙碌 结束
        if len(_global_build_items) >= 3:
            if all((i.get_state(context) == "busy" for i in _global_build_items)):
                log.info(f"全部建造槽位处于忙碌，任务结束")
                return DEFAULT_HIT_BOX


# 返回选择建造数 应该点击的位置
@AgentServer.custom_recognition("FactoryChooseNumberReco")
class FactoryChooseNumberReco(CustomRecognition):
    __next_enabled: bool = True

    def get_build_number(self, argv: CustomRecognition.AnalyzeArg) -> int:
        try:
            d = parse_params(argv.custom_recognition_param, "once_build_number")
            number = d["once_build_number"]
            assert type(number) == int and number > 0
        except Exception as e:
            log.warn(f"{argv.node_name} 解析参数失败: {e!r}")
            number = 1
        return number

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 获取变量
        build_number = self.get_build_number(argv)

        # 1) 根据建造数，动态启用或禁用 FactoryProbeNextNumberFailed
        if self.__next_enabled and build_number >= 10:
            self.__next_enabled = not context.override_pipeline(
                {"FactoryProbeNextNumberFailed": {"enabled": False}}
            )
            log.debug(f"{argv.node_name} 禁用 FactoryProbeNextNumberFailed")
        elif not self.__next_enabled and build_number < 10:
            self.__next_enabled = context.override_pipeline(
                {"FactoryProbeNextNumberFailed": {"enabled": True}}
            )
            log.debug(f"{argv.node_name} 启用 FactoryProbeNextNumberFailed")

        # 2) 建造列表
        build_items = _get_build_items_now(context, argv.image)
        if not build_items:
            log.debug(f"{argv.node_name} 建造对象为空")
            return None

        # 3) 建造对象
        choose_build = next(
            (i for i in build_items if i.get_state(context) == "choose_build"),
            None,
        )
        if choose_build is None:
            log.debug(f"{argv.node_name} 没有找到处于选择建造数量的建造对象")
            return None

        # 4) 计算点击位置并返回
        OFFSET = (-900, 150, -13, -15)
        BOX = choose_build.box
        return [
            BOX[0] + OFFSET[0] + 68 * (build_number - 1),
            BOX[1] + OFFSET[1],
            BOX[2] + OFFSET[2],
            BOX[3] + OFFSET[3],
        ]


# 若本该选择角色 却已经选完 返回相应红叉位置
@AgentServer.custom_recognition("FactoryClickCancelChooseReco")
class FactoryClickCancelChooseReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        # 1) 获取建造对象
        builds = _get_build_items_now(context, argv.image)
        if not builds:
            log.debug(f"{argv.node_name} 建造对象列表为空")
            return None

        # 2) 过滤非选择中
        item = next((i for i in builds if i.get_state(context) == "choose_build"), None)
        if item is None:
            log.debug(f"{argv.node_name} 未找到处于选择建造的对象")
            return None

        # 3) 返回
        return item.box


# ---------- action ----------


# 建造成功 建造数自增
@AgentServer.custom_action("FactoryChooseStartSuccessAct")
class FactoryChooseStartSuccessAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        global built_times
        built_times += 1
        log.debug(f"{argv.node_name} 建造成功。任务: {built_times}")
        return True


# 领取成功或失败(角色已满)都执行 从全局列表中删除
@AgentServer.custom_action("FactoryClickRewardEndAct")
class FactoryClickRewardEndAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:

        for i in _global_build_items.copy():
            # 从全局对象列表删除
            if not i.will_be_rewarded:
                continue
            _global_build_items.remove(i)
        else:
            log.debug(f"{argv.node_name} 未找到将要领取奖励的建造对象")
            return True
