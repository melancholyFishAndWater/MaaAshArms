"""assets/resource/pipeline/base.json 里通用节点的实现。

`base.json` 放"哪个任务都能引用"的通用节点，本模块放它们的识别/动作回调，注册名 = 节点名 +
后缀（识别 `<节点名>Reco`、动作 `<节点名>Act`，见 docs/zh_cn/develop/node-naming.md 第七节）。
对应关系：`BaseProbeFreezes`→`BaseProbeFreezesReco`、`BaseTaskStopError`→`BaseTaskStopErrorAct`、
`BaseBranchError`→`BaseBranchErrorAct`。

放在 agent/shared/ 下靠 agent/main.py 把它注入 sys.path 后按顶层名导入；
main.py 的 import 不能漏——装饰器只在模块导入时执行，漏了就是静默不注册。
"""

import json

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition
from maa.context import (
    Context,
    ContextEventSink,
    JRecognitionType,
)
from maa.define import OCRResult
from maa.event_sink import NotificationType
from maa.pipeline import JOCR, JTemplateMatch

from agentlog import log
from parent_tracker import candidates, father_name
from rect import DEFAULT_HIT_BOX

# ---------- Reco ----------


# 如果连续k次画面不变 则返回roi box 一般和move系列搭配判断移动前后是否有明显变化
@AgentServer.custom_recognition("BaseProbeFreezesReco")
class BaseProbeFreezesReco(CustomRecognition):
    __freezes_dict: dict[tuple[int, str], int] = {}

    def analyze(self, context: Context, argv: CustomRecognition.AnalyzeArg):

        # 提取变量
        p = (
            json.loads(argv.custom_recognition_param)
            if argv.custom_recognition_param
            else {}
        )
        from_ = p.get("from_", "unknow")  # 父节点
        thr = float(p.get("threshold", 0.99))  # 识别阈值
        k = p.get("k", 3)  # 连续不变次数
        name = f"probe_{from_}"  # 图片名字
        key = (argv.task_detail.task_id, from_)
        x, y, w, h = argv.roi

        # 保证画面处于静止
        context.wait_freezes(1000, box=(x, y, w, h))

        # 有上一张图像，则识别
        r = None
        if key in self.__freezes_dict.keys():
            r = context.run_recognition_direct(
                JRecognitionType.TemplateMatch,
                JTemplateMatch(
                    template=[name], roi=(x, y, w, h), threshold=[thr], method=5
                ),
                argv.image,
            )
        else:
            log.debug(f"{argv.node_name} 第一次识别冻结，跳过识别")

        # 判断是否冻结
        same = bool(r and r.hit)
        if same:
            log.debug(f"{argv.node_name} 检测到画面冻结")

        # 存储本帧识别
        if not context.override_image(name, argv.image[y : y + h, x : x + w]):
            print(f"override_image failed: {name}")
            same = False
            log.warn(f"{argv.node_name} 覆写图片失败，冻结次数重置")

        # 存储连续识别成功次数
        self.__freezes_dict[key] = (self.__freezes_dict.get(key, 0) + 1) if same else 0

        # 条件返回识别成功
        if self.__freezes_dict[key] >= k:
            del self.__freezes_dict[key]
            log.debug(f"{argv.node_name} 画面冻结次数超过{k}，返回识别区域box")
            return (x, y, w, h)


@AgentServer.custom_recognition("BaseProbeErrorConfirmReco")
class BaseProbeErrorConfirmReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 标题
        ocr_r1 = context.run_recognition_direct(
            JRecognitionType.OCR, JOCR([".+"], roi=(412, 243, 474, 40)), argv.image
        )
        if ocr_r1 is not None and ocr_r1.hit:
            for i in ocr_r1.filtered_results:
                assert type(i) == OCRResult
                log.info(i.text)
        else:
            log.debug(f"{argv.node_name} 未捕获到错误模态弹窗标题")

        # 内容
        ocr_r2 = context.run_recognition_direct(
            JRecognitionType.OCR, JOCR([".+"], roi=(359, 293, 566, 141)), argv.image
        )
        if ocr_r2 is not None and ocr_r2.hit:
            for i in ocr_r2.filtered_results:
                assert type(i) == OCRResult
                log.info(i.text)
        else:
            log.debug(f"{argv.node_name} 未捕获到错误模态弹窗内容")

        return DEFAULT_HIT_BOX


# ---------- Act ----------


# 始终执行失败
@AgentServer.custom_action("BaseTaskStopErrorAct")
class BaseTaskStopErrorAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        return False


# 只执行命中项的动作，不进入其 next。
@AgentServer.custom_action("BaseBranchErrorAct")
class BaseBranchErrorAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        subs = (argv.reco_detail.all_results or [None])[0]
        subs = getattr(subs, "sub_results", None) or []
        hit = next((s for s in subs if s.hit), None)
        if hit is None:
            log.ferror(f"{argv.node_name} 获取子识别失败，无法执行动作")
            return False

        r = context.run_action(hit.name, box=hit.box or (0, 0, 0, 0))
        if not bool(r and r.success):
            log.ferror(f"{argv.node_name} 执行动作 {hit.name} 失败")
            return False

        return True


# ----- BaseHitResetSink -----


# A节点命中时 若父节点B是自环节点 且 (A不为jp节点、或(A是jp且next不为空)) 清空B命中次数
# 自环: 命中节点和父节点相同
# 自环节点: 候选列表中包含自身的节点
@AgentServer.context_sink()
class _BaseHitResetSink(ContextEventSink):
    def on_node_recognition(self, context, noti_type, detail) -> None:
        # 1) 节点条件
        if noti_type != NotificationType.Succeeded:
            return

        # 2) 获取派发者节点名
        father = father_name(detail.task_id, detail.name)
        if father is None:
            log.debug(f"{detail.name} 获取父节点失败")
            return

        # 3) 自环命中 不清空
        if father == detail.name:
            return

        # 4) 获取派发者的 next 列表
        next_ = candidates(detail.task_id)
        if next_ is None:
            log.debug(f"{detail.name} 获取父节点 {father} 的 next 列表失败")
            return
        elif len(next_) == 0:
            log.debug(f"{detail.name} 父节点 {father} 的 next 列表为空")
            return

        # 5) 非自环节点 不清空
        if not any(i.name == father for i in next_):
            log.debug(
                f"{detail.name} 父节点 {father} 的 next 列表不包含自身，不清空命中次数"
            )
            return

        # 6) 提取命中节点信息
        attr = next((i for i in next_ if i.name == detail.name), None)
        if attr is None:
            log.warn(f"{detail.name} 在父节点 {father} 的 next 列表中未找到")
            return

        # 7) 是jp 且 next为空 不清空
        if attr.jump_back:
            data = context.get_node_data(detail.name)
            if data is None:
                log.debug(f"{detail.name} 是jp 且获取自身的 next 列表失败")
                return
            elif not data.get("next"):
                log.debug(
                    f"{detail.name} 是jp 且 next为空 不清空父节点 {father} 的命中次数"
                )
                return

        # 8) 不是jp 或 next不为空 清空父节点命中次数
        context.clear_hit_count(father)
