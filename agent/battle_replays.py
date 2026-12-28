from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import Context

from agentlog import log
from params import parse_params
from rect import DEFAULT_HIT_BOX, BaseValues


class _Values(BaseValues):
    # 代理完成次数
    finish_count: int = 0
    # 最大完成次数
    max_count: int = 0


values = _Values("TaskReplays")


# ---------- Reco ----------


# 判断是否满足结束次数
@AgentServer.custom_recognition("ReplaysStopTimesReco")
class ReplaysStopTimesReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if values.max_count != 0 and values.finish_count >= values.max_count:
            if values.finish_count > 0:
                log.info(f"代理结束，已完成次数：{values.finish_count}")
            return DEFAULT_HIT_BOX


# ---------- Act ----------


# 初始化任务状态
@AgentServer.custom_action("ReplaysInitAct")
class ReplaysInitAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        values.finish_count = 0
        values.max_count = 0

        try:
            p = parse_params(argv.custom_action_param, "times")
            values.max_count = p["times"]
            log.debug(f"{argv.node_name} 设置 max_count 为 {values.max_count}")
        except Exception as e:
            log.warn(f"{argv.node_name} 解析param失败: {e}，按默认 0（不限次）")

        log.info(f"代理次数: {values.max_count}")

        return True


# 完成数自增
@AgentServer.custom_action("ReplaysUpdateDefaultEndAct")
class ReplaysUpdateDefaultEndAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        values.finish_count += 1
        log.info(f"第 {values.finish_count} 次代理作战结束")
        return True
