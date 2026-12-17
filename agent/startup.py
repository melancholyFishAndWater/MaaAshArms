from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.context import Context, JRecognitionType, Rect
from maa.pipeline import JTemplateMatch

from agentlog import log


@AgentServer.custom_recognition("StartUpEnterLoginReco")
class StartUpEnterLoginReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | list[int] | None:
        # 1) 识别蓝色按钮
        blue_result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["StartUp/BlueLogin.png"], roi=(581, 363, 118, 72)),
            argv.image,
        )
        if blue_result is None:
            log.ferror("蓝色登录按钮 TemplateMatch 失败")
        elif blue_result.hit:
            return blue_result.box

        # 2) 识别是否在点击登录页面
        login_result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["StartUp/Login.png"], roi=(581, 363, 118, 72)),
            argv.image,
        )
        if login_result is None:
            log.ferror("登录页面 TemplateMatch 失败")
        elif login_result.hit:
            return [637, 387, 1, 1]

        return None
