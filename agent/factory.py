import numpy as np
from re import search
from typing import Optional, Literal, cast
from datetime import datetime, timedelta

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import (
    Context,
    JRecognitionType,
    Rect,
    TemplateMatchResult,
)
from maa.pipeline import JTemplateMatch, JOCR, JColorMatch

from agentlog import log
from direct import ocr, template
from params import parse_params
from rect import DEFAULT_HIT_BOX, offset, toTuple

# 建造数量间隔
BUILD_NUMBER_INTERVAL = 75

# 建造数
_build_number: int = 1
# 本次任务建造过的次数/今日次数(启用每日一次时)
built_times: int = 0
# 总建造对象列表
_global_build_items: list["__BuildItem"] = []


class __BuildItem:
    """
    建造对象 所有变量只与创建瞬间有关
    """

    def __init__(
        self,
        box: Rect,
        image: np.ndarray,
    ) -> None:
        """
        建造对象

        所有变量只与创建瞬间有关

        Args:
            box (Rect): 红叉 box
            image (np.ndarray): 当时图片
        """

        # 常量
        self._box: Rect = box
        self._image: np.ndarray = image
        self._created_at: datetime = datetime.now()  # 创建时间戳
        # 惰性变量
        self._dolls_image: Optional[np.ndarray] = None
        self._time: Optional[tuple[int, int]] = None
        # 特殊变量
        self.will_be_rewarded: bool = False  # 将被领取标志

    def __str__(self) -> str:
        return f"__BuildItem(id={id(self)}, created_at={self._created_at})"

    def __get_time(self, context: Context) -> Optional[tuple[int, int]]:
        """
        获取缓存的图片中，耗时显示的数字

        方法预估耗时 18.5ms

        Args:
            context (Context): 上下文

        Returns:
            Optional[tuple[int, int]]: (分钟, 秒)
        """
        if self._time is not None:
            return self._time

        # OCR 和断言

        result = ocr(
            context,
            JOCR(
                [r"\d\d:\d\d"],
                roi=toTuple(self._box),
                roi_offset=(-628, 210, 60, 0),
                only_rec=True,
            ),
            self._image,
        )
        if result is None:
            log.debug(f"OCR 失败: {self._box}")
            return None

        # 提取时间
        m = search(r"(\d\d):(\d\d)", result.text)
        if m:
            self._time = (int(m.group(1)), int(m.group(2)))
            return self._time
        else:
            log.debug(f"正则提取时间失败: {result.text}")
            return None

    def __template_match_button(
        self, context: Context, template: Literal["NeedChoose", "BuildButton"]
    ) -> bool:
        """
        获取缓存的图片中，是否符合预期模板

        Args:
            context (Context): 上下文

        方法预估耗时 <1ms

        Returns:
            bool: 是否在选择建造数量
        """
        result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(
                [f"Factory/ChooseBuild/{template}.png"],
                roi=toTuple(self._box),
                roi_offset=(-129, 170, 85, -15),
            ),
            self._image,
        )
        return result is not None and result.hit

    def __is_choose_number(self, context: Context) -> bool:
        """
        获取缓存的图片中，是否在选择建造数量

        Args:
            context (Context): 上下文

        方法预估耗时 <1ms

        Returns:
            bool: 是否在选择建造数量
        """
        return self.__template_match_button(context, "NeedChoose")

    def __is_build_button(self, context: Context) -> bool:
        """
        获取缓存的图片中，是否有建造按钮

        Args:
            context (Context): 上下文

        方法预估耗时 <1ms

        Returns:
            bool: 是否有建造按钮
        """
        return self.__template_match_button(context, "BuildButton")

    def __is_building(self, context: Context) -> bool:
        """
        获取缓存的图片中，是否建造中

        方法预估耗时 <1ms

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

    def __get_dolls_image(self) -> np.ndarray:
        """
        获取 dolls 图片

        Returns:
            np.ndarray: dolls 图片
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
    ) -> Literal[
        "busy", "rewardable", "unknown", "choose_number", "building", "build_button"
    ]:
        """
        与现在相比，获取建造对象状态

        Args:
            context (Context): 上下文

        Returns:
            Literal["busy", "rewardable", "unknown", "choose_number", "building", "build_button"]: 建造对象的状态
                - busy: 正在建造中
                - rewardable: 可领取
                - unknown: 未知状态
                - build_button: 有建造按钮
                - choose_number: 处于选择建造数量
                - building: 正在建造中
        """

        # 1) 是否与建造相关
        if self.__is_building(context):
            return "building"
        elif self.__is_choose_number(context):
            return "choose_number"
        elif self.__is_build_button(context):
            return "build_button"

        # 2) 是否可领取 或 未知
        time_ = self.__get_time(context)
        if time_ is None:
            return "unknown"
        elif datetime.now() < self._created_at + timedelta(
            minutes=time_[0], seconds=time_[1]
        ):
            return "busy"
        else:
            return "rewardable"


class __BuildItemNow(__BuildItem):
    """
    此刻图片中的建造对象

    通过红叉位置获取建造对象的 dolls 图片和耗时显示的数字
    """

    def __init__(self, box: Rect, image: np.ndarray) -> None:
        """
        Args:
            box (Rect): 红叉 box
            image (np.ndarray): 图片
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

    @property
    def will_be_rewarded(self):
        """
        Raises:
            AttributeError: 不允许访问
        """
        raise AttributeError("不允许访问 will_be_rewarded 属性")


def _get_build_items_now(context: Context, image: np.ndarray) -> list[__BuildItemNow]:
    """
    惰性返回建造对象列表，可能为空列表（没有红叉）

    根据当前页面红叉的位置，获取建造对象列表

    Args:
        context (Context): 上下文
        image (np.ndarray): 图片

    Returns:
        list[__BuildItem]: 建造对象列表
    """

    # 1) 识别与校验
    result = context.run_recognition_direct(
        JRecognitionType.TemplateMatch,
        JTemplateMatch(
            ["Factory/CancelButtonGreen.png"],
            threshold=[0.8],
            roi=(1125, 90, 111, 370),
            green_mask=True,
        ),
        image,
    )
    if result is None or not result.hit:
        log.debug("未识别到红叉，返回空建造对象列表")
        return []

    # 2) 初始化 动态建造对象列表
    build_items: list[__BuildItemNow] = []
    for i in result.filtered_results:
        assert type(i) == TemplateMatchResult
        box = i.box
        build_items.append(__BuildItemNow(box=box, image=image))

    # 3.1) 初始化临时表 行为当前建造对象列表，列为全局建造对象列表
    temp_table = np.zeros(
        (len(build_items), len(_global_build_items)),
        dtype=np.bool_,
    )
    # 3.2) 标记全局建造对象列是否已被使用
    temp_col_used = np.zeros(len(_global_build_items), dtype=np.bool_)

    # 4) 反转行遍历 减少重复匹配的可能性
    for i, item in enumerate(reversed(build_items)):
        # 反转列遍历
        for j, old_item in enumerate(reversed(_global_build_items)):
            # 若当前列已有匹配，跳过
            if temp_col_used[j]:
                continue

            # 若匹配成功，标记临时表并跳过剩余列遍历
            if item.is_same_to(context, old_item):
                temp_col_used[j] = True
                temp_table[i, j] = True
                break  # 全局唯一 跳过剩余列遍历

    # 5) 更新全局对象列表 新对象优先
    for i, item in enumerate(build_items):
        # 若不存在 则追加
        if not temp_table[i].any():
            _global_build_items.append(item)
        # 存在 更新新对象 保留特殊变量
        else:
            j = np.argmax(temp_table[i])
            old_item = _global_build_items[j]
            new_item = cast(__BuildItem, item)
            new_item.will_be_rewarded = old_item.will_be_rewarded
            _global_build_items[j] = new_item

    # 6) log
    log.debug("获取建造对象列表: " + ", ".join([f"{i}" for i in build_items]))
    log.debug(
        "当前全局建造对象列表: " + ", ".join([f"{i}" for i in _global_build_items])
    )
    return build_items


# ---------- Init ----------


# 初始化变量
@AgentServer.custom_action("FactoryInitAct")
class FactoryInitAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        global _build_number, _global_build_items
        _build_number = 1
        _global_build_items = []
        return True


# -------------------- reco --------------------


# 是否可以领取
# 若时间归零，返回红叉位置
@AgentServer.custom_recognition("FactoryClickRewardReco")
class FactoryClickRewardReco(CustomRecognition):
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

        global_item = next(
            (i for i in _global_build_items if i.is_same_to(context, item)), None
        )
        if global_item is None:
            log.debug(
                f"{argv.node_name} 未在全局建造对象列表中找到对应的建造对象: {item}"
            )
            return None
        log.debug(f"{argv.node_name} 找到全局建造对象: {global_item}")

        # 给 FactoryGetRewardNextAct 用
        global_item.will_be_rewarded = True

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
    def get_max_build_times(self, argv: CustomRecognition.AnalyzeArg) -> int:
        try:
            d = parse_params(argv.custom_recognition_param, "build_times")
            number = d["build_times"]
            assert type(number) == int and number > 0
        except Exception as e:
            log.warn(f"{argv.node_name} 解析参数失败: {e!r}")
            number = 3
        return number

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
        item = None
        for i in builds:
            state = i.get_state(context)
            if state == "choose_number" or state == "build_button":
                item = i
                break
        else:
            log.debug(f"{argv.node_name} 未找到处于选择建造的对象")
            return None

        # 3) 返回
        return item.box


# 返回选择建造数 应该点击的位置
@AgentServer.custom_recognition("FactoryChooseNumberReco")
class FactoryChooseNumberReco(CustomRecognition):
    def get_build_number(self, argv: CustomRecognition.AnalyzeArg) -> int:
        try:
            d = parse_params(argv.custom_recognition_param, "once_build_number")
            number = d["once_build_number"]
            assert type(number) == int and number > 0
        except Exception as e:
            log.warn(f"{argv.node_name} 解析参数失败: {e!r}, 使用默认建造数 1")
            number = 1
        return number

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> tuple[int, int, int, int] | None:
        # 获取变量
        global _build_number
        _build_number = self.get_build_number(argv)

        # 2) 建造列表
        build_items = _get_build_items_now(context, argv.image)
        if not build_items:
            log.debug(f"{argv.node_name} 建造对象为空")
            return None

        # 3) 建造对象
        choose_build = None
        for i in build_items:
            state = i.get_state(context)
            if state == "choose_number" or state == "build_button":
                choose_build = i
                break
        else:
            log.debug(f"{argv.node_name} 没有找到处于选择建造数量的建造对象")
            return None

        # 4) 计算点击位置并返回
        OFFSET = ((_build_number - 1) * BUILD_NUMBER_INTERVAL + -900, 150, -13, -15)
        BOX = choose_build.box
        return offset(BOX, OFFSET)


# 若满足条件 返回建造按钮区域
@AgentServer.custom_recognition("FactoryClickStartReco")
class FactoryClickStartReco(CustomRecognition):
    def get_number_box(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> Optional[Rect]:
        """
        获取建造数的 box

        Args:
            context (Context): 上下文
            argv (CustomRecognition.AnalyzeArg): 分析参数

        Returns:
            Optional[Rect]: 建造数的 box, 若未找到则返回 None
        """

        number_detail = context.tasker.get_latest_node("FactoryChooseNumber")
        if number_detail is None:
            log.debug(f"{argv.node_name} 未点击建造数，无法点击建造按钮")
            return None
        elif number_detail.recognition is None:
            log.debug(f"{argv.node_name} reco 结果为 None, 无法点击建造按钮")
            return None
        elif number_detail.recognition.box is None:
            log.debug(f"{argv.node_name} 点击区域为 None, 无法点击建造按钮")
            return None
        return number_detail.recognition.box

    def build_template(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
        roi: tuple[int, int, int, int],
    ) -> bool:
        """
        识别目标区域是否有

        Args:
            context (Context): 上下文
            argv (CustomRecognition.AnalyzeArg): 分析参数
            roi (Rect): 目标区域

        Returns:
            bool: 目标区域是否有建造按钮
        """
        result = template(
            context,
            JTemplateMatch(
                ["Factory/BuildNumberButton.png"],
                roi=roi,
            ),
            argv.image,
        )
        if result is None:
            log.debug(f"{argv.node_name} 未识别到建造按钮")
            return False
        return True

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> tuple[int, int, int, int] | None:
        # 1) 获取建造数
        number_box = self.get_number_box(context, argv)
        if number_box is None:
            return None

        # 2) 判断点击位置是否没有目标模板
        FIRST_OFFSET = (-5, 5, 10, 10)
        FIRST_BOX = offset(number_box, FIRST_OFFSET)
        result = self.build_template(context, argv, FIRST_BOX)
        if result:
            log.debug(
                f"{argv.node_name} 识别到建造数量按钮，说明还未选择建造数成功，取消点击建造按钮"
            )
            return None

        # 3) 条件识别下一个位点
        if _build_number < 10:
            NEXT_OFFSET = (BUILD_NUMBER_INTERVAL, 0, 0, 0)
            NEXT_BOX = offset(FIRST_BOX, NEXT_OFFSET)
            next_result = self.build_template(context, argv, NEXT_BOX)
            if not next_result:
                log.debug(
                    f"{argv.node_name} 识别不到下一个建造数量按钮，可能选多了数量，取消点击建造按钮"
                )
                return None

        # 4) 获取建造对象
        builds = _get_build_items_now(context, argv.image)
        if not builds:
            log.debug(f"{argv.node_name} 建造对象列表为空")
            return None

        # 5) 过滤非选择中
        item = next((i for i in builds if i.get_state(context) == "build_button"), None)
        if item is None:
            log.debug(f"{argv.node_name} 未找到可点击建造按钮的对象")
            return None

        # 6) 返回
        FINAL_OFFSET = (-129, 170, 85, -15)
        FINAL_BOX = item.box
        return offset(FINAL_BOX, FINAL_OFFSET)


# -------------------- action --------------------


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
