from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition

from rect import DEFAULT_HIT_BOX


@AgentServer.custom_recognition("EscortProbeRequiredSlotsReco")
class EscortProbeRequiredSlotsReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 委托条件不只看人数；任何位置有加号都不确认。组合识别不继承子节点的 inverse。
        plus = context.run_recognition("EscortProbeEmptySlot", argv.image)
        return DEFAULT_HIT_BOX if plus is not None and not plus.hit else None
