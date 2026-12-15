from re import search
from typing import Any, Optional, Literal
from numpy import ndarray
from datetime import datetime, timedelta

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import (
    Context,
    JRecognitionType,
    Rect,
    TemplateMatchResult,
    OCRResult,
)
from maa.pipeline import JTemplateMatch, JOCR

from agentlog import log
from direct import ocr
from params import parse_params
from rect import DEFAULT_HIT_BOX, toTuple

# 今日 建造过的次数
daily_built_times: int = 0
# 总建造对象列表
_global_build_items: list["__BuildItem"] = []
# 动态建造对象列表，给 _get_build_items 惰性加载用
_build_items: list["__BuildItem"] = []


class __BuildItem:
    """
    建造对象

    通过红叉位置获取建造对象的 dolls 图片和耗时显示的数字
    """

    def __init__(self, box: Rect, image: ndarray) -> None:
        self.__box: Rect = box
        self.__image: ndarray = image
        # 惰性加载
        self.__dolls_image: Optional[ndarray] = None
        self.__time: Optional[tuple[int, int]] = None
        # 其他变量
        self.__created_at: datetime = datetime.now()  # 创建时间戳
        self.will_be_rewarded: bool = False  # 将被领取标志

    def __str__(self) -> str:
        return f"__BuildItem(id={id(self)}, box={self.__box}, created_at={self.__created_at})"

    @property
    def box(self):
        return self.__box

    def get_state(
        self, context: Context
    ) -> Literal["busy", "rewardable", "unknown", "choose_build_or_building"]:
        """
        获取建造对象状态

        Args:
            context (Context): 上下文

        Returns:
            Literal["busy", "rewardable", "unknown", "choose_build_or_building"]: 建造对象的状态
                - busy: 正在建造中
                - rewardable: 可领取
                - unknown: 未知状态
                - choose_build_or_building: 处于选择建造数量 或 建造中
        """
        time_ = self.get_time(context)
        if time_ is None:
            return "unknown"
        elif datetime.now() < self.__created_at + timedelta(
            minutes=time_[0], seconds=time_[1]
        ):
            return "busy"
        elif self.is_choose_build_or_building(context):
            return "choose_build_or_building"
        else:
            return "rewardable"

    def get_dolls_image(self) -> ndarray:
        """
        获取 dolls 图片

        Returns:
            ndarray: dolls 图片
        """
        if self.__dolls_image is not None:
            return self.__dolls_image

        offset = (-1047, 186, 82, -33)
        box = self.__box
        x = box[0] + offset[0]
        y = box[1] + offset[1]
        w = box[2] + offset[2]
        h = box[3] + offset[3]
        self.__dolls_image = self.__image[y : y + h, x : x + w]
        return self.__dolls_image

    def get_time(self, context: Context) -> Optional[tuple[int, int]]:
        """
        获取缓存的图片中，耗时显示的数字

        Args:
            context (Context): 上下文

        Returns:
            Optional[tuple[int, int]]: 返回 (分钟, 秒) 或 None
        """
        if self.__time is not None:
            return self.__time

        # OCR 和断言
        result = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR([r"\d\d:\d\d"], roi=toTuple(self.box), roi_offset=(-628, 210, 60, 0)),
            self.__image,
        )
        if result is None or not result.hit:
            log.debug(f"获取耗时显示的数字失败: {self.__box}")
            return None

        # 提取时间
        assert type(result.best_result) == OCRResult
        m = search(r"(\d\d):(\d\d)", result.best_result.text)
        if m:
            self.__time = (int(m.group(1)), int(m.group(2)))
            return self.__time
        else:
            log.debug(f"正则提取时间失败: {result.best_result.text}")
            return None

    def is_choose_build_or_building(self, context: Context) -> bool:
        """
        获取缓存的图片中，处于选择建造数量 或 建造中

        Args:
            context (Context): 上下文

        Returns:
            bool: 是否是
        """
        return (
            ocr(
                context,
                JOCR(
                    [r"建造"], roi=toTuple(self.box), roi_offset=(130, -155, -90, -10)
                ),
                self.__image,
            )
            is not None
        )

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
        if not context.override_image("temp", self.get_dolls_image()):
            log.warn(f"{self} 保存临时图片失败")
            return False

        same_d = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["temp"], threshold=[0.8]),
            to.get_dolls_image(),
        )
        return same_d is not None and same_d.hit


def _get_build_items(context: Context, image: ndarray) -> list[__BuildItem]:
    """
    惰性返回建造对象列表，可能为空列表（没有红叉）

    根据当前页面红叉的位置，获取建造对象列表

    Args:
        context (Context): 上下文
        image (ndarray): 图片

    Returns:
        list[__BuildItem]: 建造对象列表
    """

    global _build_items
    if _build_items:
        return _build_items

    result = context.run_recognition_direct(
        JRecognitionType.TemplateMatch,
        JTemplateMatch(["Factory/CancelButtonGreen.png"], roi=(1125, 90, 111, 370)),
        image,
    )
    if result is None or not result.hit:
        return []

    _build_items.clear()
    l = result.filtered_results
    for i in l:
        assert type(i) == TemplateMatchResult
        box = i.box
        _build_items.append(__BuildItem(box=box, image=image))
    log.debug(
        "获取建造对象列表结束。" + ", ".join([f"box: {i.box}; " for i in _build_items])
    )
    log.debug(
        "当前全局建造对象列表: "
        + ", ".join([f"box: {i.box}; " for i in _global_build_items])
    )
    return _build_items


# ---------- reco ----------


# 返回第一个红叉位置
@AgentServer.custom_recognition("FactoryProbeRedCrossReco")
class FactoryProbeRedCrossReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        result = _get_build_items(context, argv.image)
        if result:
            return result[0].box
        else:
            return None


# 若时间归零，返回红叉位置
@AgentServer.custom_recognition("FactoryGetRewardReco")
class FactoryGetRewardReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        items = _get_build_items(context, argv.image)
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
            JOCR(["选择需要建造的"], roi=(184, 54, 351, 78)),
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


# 检测任务是否满足结束条件 即：满足建造次数 或 全忙碌则结束
@AgentServer.custom_recognition("FactoryCheckTaskEndReco")
class FactoryCheckTaskEndReco(CustomRecognition):
    def get_max_build_times(self, argv: CustomRecognition.AnalyzeArg) -> Optional[int]:
        try:
            d = parse_params(argv.custom_recognition_param, "build_times")
            max_ = d["build_times"]
        except Exception as e:
            log.warn(f"{argv.node_name} 解析参数失败: {e!r}")
            return None
        return max_

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 提取变量
        node_name = argv.node_name
        max_build_times = self.get_max_build_times(argv)
        if max_build_times is None:
            log.debug(f"{node_name} 获取建造次数失败，改用默认值 3")
        max_build_times = 3

        # 满足建造次数则结束
        if daily_built_times >= max_build_times:
            log.info("达到建造次数，任务结束")
            return DEFAULT_HIT_BOX

        # 获得取消按钮
        items = _get_build_items(context, argv.image)
        if not items:
            log.debug(f"{node_name} 建造对象列表为空")
            return None

        # 遍历以获得所有状态
        for i in items:
            for j in _global_build_items:
                if i.is_same_to(context, j):
                    break
            else:
                log.debug(f"{node_name} 未在全局建造对象中找到匹配项: {i}")
                _global_build_items.append(i)

        # 全忙碌则结束
        if len(_global_build_items) >= 3:
            if all((i.get_state(context) == "busy" for i in _global_build_items)):
                log.info(f"全部建造槽位处于忙碌，任务结束")
                return DEFAULT_HIT_BOX


# 移动就清空动态建造对象列表，避免误操作
@AgentServer.custom_recognition("FactoryBaseMoveReco")
class FactoryBaseMoveReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        _build_items.clear()
        log.debug(f"清空动态建造对象列表")
        return DEFAULT_HIT_BOX


# ---------- action ----------


# 初始化 FactoryProbeNumber 的 index
@AgentServer.custom_action("FactoryBranchHomeAct")
class FactoryBranchHomeAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        log.debug(f"{argv.node_name} 执行初始化")
        try:
            d = parse_params(argv.custom_action_param, "once_build_number")
            r = context.override_pipeline(
                {"FactoryProbeNumber": {"index": d["once_build_number"] - 1}}
            )
            if not r:
                log.warn(f"{argv.node_name} 覆写失败 可能影响建造数")
        except Exception as e:
            log.warn(f"{argv.node_name} 初始化失败: {e!r}")

        return True


# 建造成功 建造数自增
@AgentServer.custom_action("FactoryChooseStartSuccessAct")
class FactoryChooseStartSuccessAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        global daily_built_times
        daily_built_times += 1
        log.debug(
            f"{argv.node_name} 建造成功，建造数加一，当前数量: {daily_built_times}"
        )
        return True


# 领取成功或失败(角色已满)都执行 从全局列表中删除
@AgentServer.custom_action("FactoryClickRewardEndAct")
class FactoryClickRewardEndAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        global_item = next((i for i in _global_build_items if i.will_be_rewarded), None)
        if global_item is None:
            log.warn(f"{argv.node_name} 未找到将要领取奖励的建造对象")
            return True

        # 遍历图片分析相识度
        for item in _global_build_items.copy():
            if item.is_same_to(context, global_item):
                _global_build_items.remove(global_item)
                _build_items.remove(item)
                log.debug(f"{argv.node_name} 已删除领取成功的建造对象: {item}")
                break
        return True
