"""
维修会任务的组合识别。

纯 pipeline 表达不了「有忙碌按钮 且 没有接取按钮 且 没有完成按钮」
"""

from maa.agent.agent_server import AgentServer
from maa.context import Context, Rect
from maa.custom_recognition import CustomRecognition
from maa.pipeline import JRecognitionType, JTemplateMatch

from agentlog import log
from direct import template
from rect import DEFAULT_HIT_BOX


@AgentServer.custom_recognition("MaintenanceStopAllBusyReco")
class MaintenanceStopAllBusyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 卡片右侧那一列：三种按钮都只出现在这里
        _ROI = (1021, 162, 134, 311)

        # 有加速齿轮
        positive = template(
            context,
            JTemplateMatch(["Maintenance/Busy.png"], roi=_ROI),
            argv.image,
        )
        if positive is None:
            log.debug(f"{argv.node_name} 没有齿轮")
            return None

        # 没有可接取 和 可领取
        negative = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["Maintenance/Able.png", "Maintenance/Done.png"], roi=_ROI),
            argv.image,
        )
        if negative is not None:
            log.debug(f"{argv.node_name} 有可接取或可领取")
            return None

        return DEFAULT_HIT_BOX
