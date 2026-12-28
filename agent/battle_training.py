from typing import Any
from numpy import ndarray, dtype

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import (
    Context,
    JRecognitionType,
    Rect,
    OCRResult,
)
from maa.pipeline import JActionType, JStopTask, JTemplateMatch, JOCR

from agentlog import log
from direct import template
from params import parse_attach, parse_params
from rect import DEFAULT_HIT_BOX, to_tuple, BaseValues

# 总关卡名
_all = ["战斗演习", "狩猎行动", "拓展训练", "资源筹备"]
_levels = {"一", "二", "三", "四", "五", "六"}


class _Values(BaseValues):
    # 要进行的训练所关卡名: 难度，存储模块也会读写
    battle_targets: dict[str, str] = {}
    # 完成的关卡
    done_targets: set[str] = set()
    # 当前关卡名
    selected_level_name: str = ""
    # 列表向下查找时，手指向上拖。每次进入关卡重新开始。
    move: str = "BaseMoveUp"


values = _Values("TaskTraining")


# ---------- Reco ----------


# 识别所有已完成关卡的关卡名
@AgentServer.custom_recognition("TrainingProbeStatusReco")
class TrainingProbeStatusReco(CustomRecognition):

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> (
        CustomRecognition.AnalyzeResult
        | Rect
        | list[int]
        | ndarray[tuple[Any, ...], dtype[Any]]
        | tuple[int, int, int, int]
        | None
    ):
        # 提取变量
        node_name = argv.node_name

        # 识别关卡
        r = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR(
                ["0", "0/1"],
                roi=(192, 524, 900, 68),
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
        if r is None or not r.hit:
            log.debug(f"{node_name} 识别关卡剩余次数失败，可能未进行过战斗")
            return DEFAULT_HIT_BOX

        # 获取已完成的关卡
        found: set[str] = set()
        for i in r.filtered_results:
            assert type(i) == OCRResult

            # 识别关卡名字
            r2 = context.run_recognition_direct(
                JRecognitionType.OCR,
                JOCR(
                    _all,
                    roi=to_tuple(i.box),
                    roi_offset=(-63, -243, 172, 42),
                ),
                argv.image,
            )
            if r2 is None or not r2.hit:
                log.debug(f"{node_name} 识别关卡名字失败")
                continue
            b_r2 = r2.best_result
            assert type(b_r2) == OCRResult

            # 提取关卡信息
            name = next((k for k in _all if k in b_r2.text), None)
            if name is None:
                log.debug(f"{node_name} 识别到的关卡名无法匹配: {b_r2.text}")
                continue

            # 追加
            values.done_targets.add(name)
            found.add(name)

        # 日志
        if found:
            log.info(f"识别到以下关卡完成: {", ".join(found)}")

        # 校验
        if len(found) != len(r.filtered_results):
            log.warn(
                f"{node_name} 识别到的训练所关卡名数量与相应的状态数量不匹配，可能会出现非预期的情况。名字数 {len(found)} / 状态数 {len(r.filtered_results)}"
            )

        # 准备写入更新 尝试覆写
        names = [i for i in found if i in values.battle_targets]
        if names:
            times = len(
                [i for i in values.battle_targets if i not in values.done_targets]
            )
            dic = {
                argv.node_name: {"next": ["TrainingDailyUpdate"]},
                "TrainingDailyUpdate": {
                    "custom_action_param": {"name": names},
                    "next": ["BaseTaskStop"] if times == 0 else [],
                },
            }
            ov_r2 = context.override_pipeline(dic)
            if not ov_r2:
                log.warn("更新训练所每日状态失败")

        return DEFAULT_HIT_BOX


# 判断是否可以结束 返回box表示全部完成
@AgentServer.custom_recognition("TrainingStopTaskEndReco")
class TrainingStopTaskEndReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> (
        CustomRecognition.AnalyzeResult
        | Rect
        | list[int]
        | ndarray[tuple[Any, ...], dtype[Any]]
        | tuple[int, int, int, int]
        | None
    ):
        if len(values.done_targets) >= len(values.battle_targets):
            if all((i in values.done_targets for i in values.battle_targets)):
                return DEFAULT_HIT_BOX

        # INFO TrainingEnterOne 的 max_hit 是命中次数；用尽后按今日无可练收口。
        # 必须放在常规完成校验之后，避免覆盖正常的 done_targets 判定。
        if (
            len(values.battle_targets) > 0
            and context.get_hit_count("TrainingEnterOne") >= 4
        ):
            missing = [
                i for i in values.battle_targets if i not in values.done_targets
            ]
            log.warn(
                f"{argv.node_name} TrainingEnterOne 已用尽 max_hit=4，按今日无可练结束；未完成目标: {missing}"
            )
            return DEFAULT_HIT_BOX


# 识别关卡名 返回还有挑战次数的关卡名字box
@AgentServer.custom_recognition("TrainingEnterOneReco")
class TrainingEnterOneReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        # 提取变量
        node_name = argv.node_name

        # 识别关卡次数
        r = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR(
                ["0", "0/1", "1", "1/1"],
                roi=(192, 524, 900, 68),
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
        if r is None or not r.hit:
            log.debug(f"{node_name} 识别关卡剩余次数失败")
            return

        # 遍历识别出第一个可选的关卡名
        expected = list(values.battle_targets.keys())
        values.selected_level_name = ""
        for i in r.filtered_results:
            assert type(i) == OCRResult

            # 条件识别关卡名字
            if values.selected_level_name == "":
                level_name_r = context.run_recognition_direct(
                    JRecognitionType.OCR,
                    JOCR(
                        expected,
                        roi=to_tuple(i.box),
                        roi_offset=(-63, -243, 126, 42),
                    ),
                    argv.image,
                )
                if level_name_r is None or not level_name_r.hit:
                    log.debug(f"{node_name} 识别关卡名字失败")
                    continue
                level_best_name_r = level_name_r.best_result
                assert type(level_best_name_r) == OCRResult

                # 提取关卡信息
                name = next(
                    (k for k in values.battle_targets if k in level_best_name_r.text), None
                )
                if name is None:
                    log.debug(
                        f"{node_name} 识别到的关卡名无法匹配: {level_best_name_r.text}"
                    )
                    continue

                # 已经进行过 跳过
                if name in values.done_targets:
                    continue

                # 识别到关卡没有剩余次数
                if "0" in i.text:
                    log.debug(
                        f"{node_name} 识别到的关卡没有剩余次数: name={name} text={i.text}"
                    )
                    values.done_targets.add(name)
                    continue

                values.selected_level_name = name

        # 条件返回和覆写
        if values.selected_level_name != "":
            level = values.battle_targets[values.selected_level_name]
            values.move = "BaseMoveUp"
            context.clear_hit_count("TrainingMoveDifficulty")
            ov_r = context.override_pipeline(
                {
                    "TrainingEnterOne": {
                        "focus": {
                            "Node.Action.Starting": f"进入{values.selected_level_name}"
                        }
                    },
                    "TrainingEnterFormation": {
                        "custom_recognition_param": {"level": level},
                        "focus": {
                            "Node.Action.Starting": f"选择{values.selected_level_name} 难度{level}"
                        },
                    },
                    "TrainingDailyUpdate": {
                        "custom_action_param": {
                            "name": [values.selected_level_name]
                        }
                    },
                }
            )
            if not ov_r:
                log.debug(f"{node_name} 覆写提示日志失败")

            # 返回文字位置
            return level_best_name_r.box


# 识别关卡难度 返回匹配难度的出击按钮box
@AgentServer.custom_recognition("TrainingEnterFormationReco")
class TrainingEnterFormationReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> (
        CustomRecognition.AnalyzeResult
        | Rect
        | list[int]
        | ndarray[tuple[Any, ...], dtype[Any]]
        | tuple[int, int, int, int]
        | None
    ):
        # 提取变量
        node_name = argv.node_name
        level = ""
        try:
            p = parse_params(argv.custom_recognition_param, "level")
            level = str(p["level"]).strip()
        except Exception as e:
            log.error(f"{node_name} 解析param失败: {e}")
            return
        if level not in _levels:
            log.error(f"{node_name} 非法难度参数: {level!r}")
            return

        # 识别难度
        result = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR([r"难度.+"], roi=(470, 125, 158, 434)),
            argv.image,
        )
        if not result or not result.hit:
            log.debug(f"{node_name} 识别难度失败")
            return

        # 遍历判断关卡难度
        for i in result.filtered_results:
            assert type(i) == OCRResult
            if level in i.text:
                return (960, i.box[1], 93, 97)


@AgentServer.custom_recognition("TrainingMoveDifficultyReco")
class TrainingMoveDifficultyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 关卡标题长度不同，横向放宽；纵向只允许端点偏移 2 px。
        # 在中途看到一/六的局部文字不能换向，否则出击按钮可能还没露全。
        if template(
            context,
            JTemplateMatch(["Training/DifficultyOne.png"], roi=(470, 141, 158, 34), threshold=[0.9]),
            argv.image,
        ):
            values.move = "BaseMoveUp"
        elif template(
            context,
            JTemplateMatch(["Training/DifficultySix.png"], roi=(470, 512, 158, 34), threshold=[0.9]),
            argv.image,
        ):
            values.move = "BaseMoveDown"
        else:
            # 中途沿用上一方向，非训练所页面不滑动。
            home = context.run_recognition("TrainingProbeHomeName", argv.image)
            if not home or not home.hit:
                return None
        return DEFAULT_HIT_BOX


# ---------- Act ----------


@AgentServer.custom_action("TrainingMoveDifficultyAct")
class TrainingMoveDifficultyAct(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        # 单程约 3 次滑动，允许往返及少量无效滑动。每次滑动后先重试目标。
        if context.get_hit_count(argv.node_name) > 8:
            log.error(f"{values.selected_level_name} 滑动 8 次仍未找到目标难度")
            return False
        result = context.run_action(values.move)
        return result is not None and result.success


# 初始化
@AgentServer.custom_action("TrainingInitAct")
class TrainingInitAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        try:
            attach = parse_attach(context, argv)
        except Exception as e:
            log.error(f"{argv.node_name} 参数解析失败: {e}")
            return False

        # INFO agent 进程跨 task 常驻，每次任务初始化必须复位上一轮完成状态
        values.battle_targets.clear()
        values.done_targets.clear()
        values.selected_level_name = ""
        values.battle_targets.update({k: v for k, v in attach.items() if v != "不进行"})
        for name, level in values.battle_targets.items():
            if not isinstance(level, str) or level.strip() not in _levels:
                log.error(f"{argv.node_name} {name} 非法难度参数: {level!r}")
                return False
        if len(values.battle_targets) == 0:
            log.info(f"{argv.node_name} 未选择任何训练所关卡，任务结束")
            context.run_action_direct(JActionType.StopTask, JStopTask())
            return True

        # INFO 直接 post_task 不走 interface 的面板覆写，在 task 级补胜利记录链
        ov = context.override_pipeline(
            {"BattleProbeWinEnd": {"next": ["TrainingUpdateBattleWin"]}}
        )
        if not ov:
            log.error(f"{argv.node_name} 注入 BattleProbeWinEnd.next 失败")
            return False

        return True


# 战斗胜利 追加完成关卡
@AgentServer.custom_action("TrainingUpdateBattleWinAct")
class TrainingUpdateBattleWinAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        if values.selected_level_name not in _all:
            log.ferror(
                f"{argv.node_name} 非法的关卡名字: {values.selected_level_name}"
            )
            return False
        values.done_targets.add(values.selected_level_name)
        return True
