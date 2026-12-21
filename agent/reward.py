"""奖励模块 Custom 回调。"""

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.context import Context

from agentlog import log
from rect import DEFAULT_HIT_BOX


@AgentServer.custom_recognition("RewardStopDoneReco")
class RewardStopDoneReco(CustomRecognition):
    # 分支入口 -> 该分支可接受的任一结果节点
    _CHECKS: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("MissionBranchReward", ("MissionEnterHome", "MissionProbeUnrewardable")),
        ("SikuBranchReward", ("SikuEnterHome", "SikuProbeUnrewardable")),
        ("ShopEnterHome", ("ShopEnterHome",)),
    )

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        for branch, outcomes in self._CHECKS:
            data = context.get_node_data(branch) or {}
            if not data.get("enabled", True):
                continue
            if any(context.get_hit_count(name) > 0 for name in outcomes):
                continue
            log.info(f"{argv.node_name} 奖励分支 {branch} 无结果节点命中，任务按失败处理")
            return None
        return DEFAULT_HIT_BOX
