from re import search
from typing import Literal
from datetime import timedelta, datetime

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import (
    Context,
    JRecognitionType,
    Rect,
    RecognitionDetail,
    OCRResult,
    OrRecognitionResult,
)
from maa.pipeline import JOCR, JActionType, JStopTask, JOr, JColorMatch

from agentlog import log
from params import parse_attach
from rect import DEFAULT_HIT_BOX, BaseValues, to_tuple, is_hit
from store import Store

# 总章节及其大关
CHAPTER: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("边境巡回篇·上", ("荒原", "结晶废墟", "沙漠", "沙漠腹地", "冰原", "冰原核心")),
    ("边境巡回篇·下", ("森丘", "森丘深处", "火山", "火山中心")),
    ("废都残响篇", ("禁区边缘", "荒芜禁区", "污染区", "辐射区", "核心辐射区")),
    ("空王座篇·上", ("阴霾腹地", "文明坟场", "至高废墟")),
    ("空王座篇·下", ("阴霾深处", "疮痍废土", "深渊之底", "失落世界")),
    ("红帷幕·上", ("光辉年代", "反叛的种子", "先知的衣钵")),
    ("红帷幕·下", ("预言者之道", "天使祭祀场", "灰烬战线")),
    ("铁幕残照", ("无主之地", "死城")),
)
# 总章节名
CHAPTER_NAMES: tuple[str, ...] = tuple(i[0] for i in CHAPTER)
# 章节名: 索引
_CHAPTER_INDEX = {name: index for index, name in enumerate(CHAPTER_NAMES)}


class _Values(BaseValues):
    # 目标章节名
    target_chapter: str = "边境巡回篇·上"
    # 大关名
    stage_name: str = "结晶废墟"
    # 目标小关的数字
    level: int = 10
    # 配置的委派次数
    times: int = 0
    # 实际目标委派次数
    number: int = 0
    # 最大委派次数
    max: int = 0
    # 移动方向，默认右滑
    move: Literal["BaseMoveRight", "BaseMoveLeft"] = "BaseMoveRight"
    # 当前章节名
    current_chapter_name: str = CHAPTER_NAMES[0]
    # 上一次是否点击的是下一章
    last_click_next: bool = False


values = _Values("TaskEntrust")

# 可领取奖励的时间
_rewardable_by_timestamp: Store[str] = Store[str](
    "entrust_rewardable_by_timestamp", lambda: "0"
)


def get_level_ocr(
    context: Context, argv: CustomRecognition.AnalyzeArg
) -> RecognitionDetail | None:
    """
    进行关卡小节数ocr

    Args:
        context (Context): 上下文
        argv (CustomRecognition.AnalyzeArg): 参数

    Returns:
        RecognitionDetail | None: 识别结果
    """
    return context.run_recognition_direct(
        JRecognitionType.OCR,
        JOCR(
            [r"-\d{1,2}"],
            roi=(158, 290, 991, 346),
            replace=[
                ["O", "0"],
                ["o", "0"],
                ["D", "0"],
                ["d", "0"],
                ["c", "0"],
                ["C", "0"],
            ],
        ),
        argv.image,
    )


def get_ocr_level_times(
    context: Context, argv: CustomRecognition.AnalyzeArg
) -> OCRResult | None:
    """获取当前委派次数

    Raises:
        Exception: 识别失败时抛出异常
    """

    node_name = argv.node_name

    # 条件识别 今日剩余次数
    if values.number == 0 or values.max == 0:
        # 识别数字
        r = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR([r"\d+/\d+"], roi=(396, 591, 61, 28)),
            argv.image,
        )
        if r is None or not r.hit:
            raise Exception("识别本日剩余次数失败")
        b_r = r.best_result
        assert type(b_r) == OCRResult

        # 正则匹配剩余次数
        m = search(r"(\d+)/\d+", b_r.text)
        if m is None:
            raise Exception("剩余次数正则匹配失败")

        # 设置最大次数
        values.max = int(m.group(1))
        if values.times > 0:
            values.number = min(values.times, values.max)
        else:
            values.number = values.max

        # 覆写日志
        result = context.override_pipeline(
            {
                node_name: {
                    "focus": {"Node.Action.Succeeded": f"委派 {values.number} 次"}
                }
            }
        )
        if not result:
            log.debug(f"{node_name} 覆写委派次数日志失败")

    # 识别当前次数
    r2 = context.run_recognition_direct(
        JRecognitionType.OCR,
        JOCR(
            [r"\d{1,2}"],
            roi=(375, 640, 56, 33),
            replace=[
                ["O", "0"],
                ["o", "0"],
                ["D", "0"],
                ["d", "0"],
                ["c", "0"],
                ["C", "0"],
            ],
        ),
        argv.image,
    )
    if r2 is None or not r2.hit:
        return

    assert type(r2.best_result) == OCRResult
    return r2.best_result


def get_difference_number(
    context: Context, argv: CustomRecognition.AnalyzeArg
) -> int | None:
    """返回实际委派次数与当前画面派遣次数的差值

    Raises:
        Exception: 识别失败时抛出异常
    """
    try:
        r = get_ocr_level_times(context, argv)
    except Exception as e:
        raise e

    if r is None:
        log.debug(f"{argv.node_name} 识别委派剩余次数失败")
        return

    result = values.number - int(r.text)
    log.debug(f"{argv.node_name} 识别实际委派次数与当前画面派遣次数的差值: {result}")
    return result


# ---------- Reco ----------


# 返回匹配的大关名 box
@AgentServer.custom_recognition("EntrustEnterStageReco")
class EntrustEnterStageReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        node_name = argv.node_name

        # 1) 识别关卡名
        r = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR([values.stage_name], roi=(380, 127, 826, 447)),
            image=argv.image,
        )
        if r is None or not r.hit:
            log.debug(f"{node_name} 未匹配到符合章节名")
            return None

        # 2) 识别关卡是否解锁
        assert r.box is not None
        r_unlock = context.run_recognition_direct(
            JRecognitionType.ColorMatch,
            JColorMatch(
                lower=[[199, 141, 0]],
                upper=[[255, 193, 10]],
                roi=to_tuple(r.box),
                roi_offset=(-65, -85, 49, 60),
                count=1500,
            ),
            argv.image,
        )
        if not is_hit(r_unlock):
            log.info(f"关卡 {values.stage_name} 未解锁，任务结束")
            context.run_action_direct(JActionType.StopTask, JStopTask())
            return None
        return r.box


# 识别关卡小节 返回数字 box
@AgentServer.custom_recognition("EntrustChooseLevelReco")
class EntrustChooseLevelReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | list[int] | None:
        # 提取变量
        node_name = argv.node_name

        r = get_level_ocr(context, argv)
        if r is None or not r.hit:
            log.debug(f"{node_name} 识别关卡数字失败")
            return

        for i in r.filtered_results:
            assert type(i) == OCRResult

            m = search(r".*(\d\d)", i.text)
            if not m:
                continue

            if int(m.group(1)) == values.level:
                log.debug(f"识别到匹配关卡数字: {i.box}")
                return i.box


# 返回当前画面委派次数是否满足抬起
@AgentServer.custom_recognition("EntrustProbeCanStartReco")
class EntrustProbeCanStartReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        try:
            r = get_difference_number(context, argv)
        except Exception as e:
            log.debug(f"{argv.node_name} 识别委派次数失败: {e!r}")
            return
        if r is None:
            return
        if r == 0:
            return DEFAULT_HIT_BOX


# 返回是否应该点击加号
@AgentServer.custom_recognition("EntrustClickPlusReco")
class EntrustClickPlusReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        try:
            r = get_difference_number(context, argv)
        except Exception as e:
            log.debug(f"{argv.node_name} 识别委派次数失败: {e!r}")
            return
        if r is None:
            return
        if r > 0:
            return [465, 642, 22, 24]


# 返回是否应该点击减号
@AgentServer.custom_recognition("EntrustClickMinusReco")
class EntrustClickMinusReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        try:
            r = get_difference_number(context, argv)
        except Exception as e:
            log.debug(f"{argv.node_name} 识别委派次数失败: {e!r}")
            return
        if r is None:
            return
        if r < 0:
            return [319, 642, 22, 24]


# 返回是否可以领取奖励
@AgentServer.custom_recognition("EntrustRewardableNowReco")
class EntrustRewardableNowReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if (
            not _rewardable_by_timestamp.is_default()
            and datetime.now().timestamp() >= float(_rewardable_by_timestamp.value)
        ):
            return DEFAULT_HIT_BOX


# 返回是否有未领取的委派奖励窗口
@AgentServer.custom_recognition("EntrustRewardableLateReco")
class EntrustRewardableLateReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if not _rewardable_by_timestamp.is_default():
            return DEFAULT_HIT_BOX


# 返回是否委派完剩余次数
@AgentServer.custom_recognition("EntrustProbeTouchMaxReco")
class EntrustProbeTouchMaxReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        try:
            r = get_ocr_level_times(context, argv)
        except Exception as e:
            log.debug(f"{argv.node_name} 识别委派次数失败: {e!r}")
            return

        if r is None:
            return

        if values.number == 0:
            log.ferror(f"{argv.node_name} 错误 不可能出现的实际委派数字0 任务结束")
            context.override_pipeline(
                {"EntrustBranchTouchMax": {"next": ["BaseTaskStopError"]}}
            )
            return DEFAULT_HIT_BOX

        if values.max <= values.times:
            return DEFAULT_HIT_BOX


# 返回是否在目标大关内
@AgentServer.custom_recognition("EntrustProbeStageTextReco")
class EntrustProbeStageTextReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        r = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR([values.stage_name], roi=(808, 103, 207, 31)),
            argv.image,
        )
        if r is None or not r.hit:
            log.debug(f"{argv.node_name} 识别大关名字失败")
            return

        for i in r.filtered_results:
            assert type(i) == OCRResult
            if values.stage_name not in i.text:
                log.debug(
                    f"{argv.node_name} 识别的大关名不匹配 "
                    f"{values.stage_name}/{i.text}"
                )
                continue
            else:
                return DEFAULT_HIT_BOX


# 返回上一章还是下一章的box
@AgentServer.custom_recognition("EntrustClickSwitchChapterReco")
class EntrustClickSwitchChapterReco(CustomRecognition):
    def get_format(self, chapter_name: str) -> str:
        _index: int = _CHAPTER_INDEX[chapter_name]
        return f"{_index}_{chapter_name}"

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        node_name = argv.node_name

        # 1) 初始化 targets 列表
        # 命名规则为 index_章节名
        current_index = _CHAPTER_INDEX[values.current_chapter_name]
        current_formatted = values.current_chapter_name

        # 1.1) 左侧候选
        left_candidates = [
            f"{i}_{CHAPTER_NAMES[i]}" for i in range(current_index - 1, -1, -1)
        ]

        # 1.2) 右侧候选
        right_candidates = [
            f"{i}_{CHAPTER_NAMES[i]}"
            for i in range(current_index + 1, len(CHAPTER_NAMES))
        ]

        # 1.3) 排列候选优先级 下一个章节优先
        if values.last_click_next:
            preferred, other = right_candidates, left_candidates
        else:
            preferred, other = left_candidates, right_candidates
        if not preferred:
            preferred, other = other, preferred

        # 1.4) 分组 第一候选 > 第二候选 > 其他候选
        second_group = [f"{current_index}_{current_formatted}"] + preferred[1:]
        groups = [[preferred[0]], second_group]
        if other:
            groups.append(other)

        # 2) 识别当前章节 当前节点优先
        for i in groups:
            or_r = context.run_recognition_direct(
                JRecognitionType.Or,
                JOr(
                    [
                        {
                            "recognition": "TemplateMatch",
                            "template": [f"Entrust/Chapters/{j}.png"],
                            "green_mask": True,
                            "threshold": 0.93,
                            "roi": (0, 340, 523, 249),
                            "sub_name": j.split("_", 1)[1],
                        }
                        for j in i
                    ]
                ),
                argv.image,
            )
            if or_r is None or not or_r.hit:
                log.debug(f"{node_name} 识别章节失败 下一轮候选")
                continue
            assert or_r.best_result
            assert type(best := or_r.best_result) is OrRecognitionResult
            subs = best.sub_results
            hit_detail = next(i for i in subs if i.hit)
            values.current_chapter_name = hit_detail.name
            break
        else:
            log.warn(f"{node_name} 未识别到当前章节名")
            return

        # 2) 获取当前章节索引和目标章节索引
        current_index = _CHAPTER_INDEX[values.current_chapter_name]
        target_index = _CHAPTER_INDEX[values.target_chapter]
        log.debug(f"{node_name} current: {current_index}, target: {target_index}")

        # 3) 返回点击区域 不容易识别到下一章的文字 直接点击固定区域 识别是否完成此章节会容易点且方便
        if current_index < target_index:
            ocr_r2 = context.run_recognition_direct(
                JRecognitionType.OCR,
                JOCR([r"(\d)/\1"], roi=(45, 527, 125, 40)),
                argv.image,
            )
            if ocr_r2 is None:
                log.debug(f"{node_name} 识别当前章节是否完成失败")
            elif not ocr_r2.hit:
                log.warn(
                    "当前章节未完成 无法前往下一章 请确保大关名字输入正确 任务结束"
                )
                context.run_action_direct(JActionType.StopTask, JStopTask())
                return

            values.last_click_next = True
            return [1247, 280, 1, 1]  # 下一章
        elif current_index > target_index:
            values.last_click_next = False
            return [37, 279, 1, 1]  # 上一章


# ---------- Action ----------


# 初始化任务状态
@AgentServer.custom_action("EntrustInitAct")
class EntrustInitAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        node_name = argv.node_name
        try:
            values.move = "BaseMoveRight"
            attach = parse_attach(context, argv, "stage_name", "level", "times")
            values.stage_name = attach["stage_name"]
            t_target_chapter = next(
                (i[0] for i in CHAPTER if any(values.stage_name in j for j in i[1])),
                None,
            )  # 子串匹配 确保只填一部分大关名也能匹配中
            if t_target_chapter is None:
                log.error(
                    f"未找到 {values.stage_name} 所属章节名，请确认大关名是否正确"
                )
                r = context.run_action_direct(JActionType.StopTask, JStopTask())
                return r is not None and r.success

            values.target_chapter = t_target_chapter
            values.level = attach["level"]
            values.times = attach["times"]
            values.number = 0
            values.max = 0
            return True
        except Exception as e:
            log.debug(f"{node_name} 解析attach失败")
            log.ferror(f"{e}")
            return False


# 设置领奖时间
@AgentServer.custom_action("EntrustClickStartSuccessAct")
class EntrustClickStartSuccessAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        time_ = datetime.now() + timedelta(seconds=30)
        _rewardable_by_timestamp.set(str(time_.timestamp()))
        return True


@AgentServer.custom_action("EntrustUpdateRewardAct")
class EntrustUpdateRewardAct(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _rewardable_by_timestamp.reset()
        return True


# 领取超时处理 防止部分任务强制失败
@AgentServer.custom_action("EntrustStopRewardTimeoutAct")
class EntrustStopRewardTimeoutAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        log.warn(f"{argv.node_name} 领取委派奖励超时，部分任务可能会失败")
        return True


# ----- EntrustMoveToFind -----


# 识别画面 并修改移动方向
@AgentServer.custom_recognition("EntrustMoveToFindReco")
class EntrustMoveToFindReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | list[int] | None:
        node_name = argv.node_name

        # 识别
        r = get_level_ocr(context, argv)
        if r is None:
            log.debug(f"{node_name} 识别关卡数字失败")
            return

        # 遍历提取
        numbers = []
        for i in r.filtered_results:
            assert type(i) == OCRResult

            try:
                m = search(r"-(\d+)", i.text)
                if m is None:
                    log.debug(f"{node_name} 未提取到数字: {i.text!r}")
                    continue
                numbers.append(int(m.group(1)))
            except Exception as e:
                log.debug(f"{node_name} 将识别结果转化失败: {e!r}")
                continue

        # 校验提取
        if len(numbers) == 0:
            log.debug(f"{node_name} 未提取到有效数字")
            return

        # 右滑取最小 左滑取最大
        number = min(numbers) if values.move == "BaseMoveRight" else max(numbers)

        # 校验数字
        if number <= 0:
            log.debug(f"{node_name} 识别到当前画面关卡数字不为正数: {number}")
            return

        # 修改移动方向
        if number >= values.level:
            log.debug(f"{node_name} 设置移动方式为右滑")
            values.move = "BaseMoveRight"
        else:
            log.debug(f"{node_name} 设置移动方式为左滑")
            values.move = "BaseMoveLeft"

        return DEFAULT_HIT_BOX


# 移动画面
@AgentServer.custom_action("EntrustMoveToFindAct")
class EntrustMoveToFindAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        r = context.run_action(values.move)
        if r is not None and r.success:
            return True
        return False
