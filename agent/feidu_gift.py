from re import search

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.context import Context, OCRResult
from maa.pipeline import JOCR

from agentlog import log
from rect import DEFAULT_HIT_BOX, to_tuple, BaseValues
from direct import ocr


class _Values(BaseValues):
    # reco_id: 礼物变化数量
    diff_gift_count: dict[int, int] = {}
    # reco_id: 初始礼物数量
    org_gift_count: dict[int, int] = {}
    # 当前任务 id
    current_task_id: int | None = None


values = _Values("TaskGift")


# ---------- reco ----------


# 识别礼物数量。若识别到的礼物数量差值大于等于3，则认为送完了，然后返回 box
@AgentServer.custom_recognition("GiftBranchFinishReco")
class GiftBranchFinishReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 1) 获取选择礼物的节点信息
        d = context.tasker.get_latest_node("GiftChooseFirstGift")
        if d is None:
            log.debug(f"{argv.node_name} 获取节点 GiftChooseFirstGift 的信息失败")
            return None
        elif d.recognition is None:
            log.debug(
                f"{argv.node_name} 节点 GiftChooseFirstGift 的 recognition 信息为空"
            )
            return None
        elif d.recognition.box is None:
            log.debug(f"{argv.node_name} 节点 GiftChooseFirstGift 的 box 信息为空")
            return None

        # 2) 准备变量
        task_id = argv.task_detail.task_id
        reco_id = d.recognition.reco_id
        diff_gift_count = values.diff_gift_count
        org_gift_count = values.org_gift_count

        # 3) 如果当前任务id不等于上一次的任务id 则清空字典
        if values.current_task_id != task_id:
            values.current_task_id = task_id
            diff_gift_count.clear()
            org_gift_count.clear()

        # 4.1) 如果没有原始礼物数字则 ocr
        if reco_id not in org_gift_count:
            # 4.2) 类型校验
            if not type(d.recognition.best_result) == OCRResult:
                log.ferror(
                    f"{argv.node_name} GiftChooseFirstGift 节点 best_result 类型不合法 type={type(d.recognition.best_result)}"
                )
                return None

            # 4.3) 获取原始数字
            m = search(r"(\d+)", d.recognition.best_result.text)
            if m is None:
                log.ferror(
                    f"{argv.node_name} best_result 中的 OCR 识别的礼物数量不合法 r.text={d.recognition.best_result.text}"
                )
                return None
            org_number = int(m.group(1))

            # 4.4) 校验数字
            if org_number < 0:
                log.ferror(
                    f"{argv.node_name} OCR 识别的礼物数量为负数 org_number={org_number}"
                )
                return None
            org_gift_count[reco_id] = org_number

        # 5) 基于当时 box 获取现在的礼物数量
        r = ocr(
            context,
            jocr=JOCR(
                [r"[xX]?\d+"],
                roi=to_tuple(d.recognition.box),
                roi_offset=(-40, -40, 80, 80),
            ),
            image=argv.image,
        )
        if r is None:
            log.debug(f"{argv.node_name} 节点 OCR 识别失败")
            return None

        # 6) 获取当前数字
        m2 = search(r"(\d+)", r.text)
        if m2 is None:
            log.debug(f"{argv.node_name} 节点 OCR 识别的礼物数量不合法 r.text={r.text}")
            return None
        number = int(m2.group(1))

        # 7) 校验数字
        if number < 0:
            log.warn(f"{argv.node_name} OCR 识别的礼物数量为负数 number={number}")
            return None

        # 8.1) 准备数据
        diff_gift_count[reco_id] = diff_gift_count.get(reco_id, 0)
        diff_number = org_gift_count[reco_id] - number

        # 8.2) 若差值大于当前值
        if diff_number > diff_gift_count[reco_id]:
            # 8.3) 防止 ocr 识别数字抖动过大 宁愿增加缓慢也不误判
            if diff_number - diff_gift_count[reco_id] <= 3:
                diff_gift_count[reco_id] = diff_gift_count[reco_id] + 1
            else:
                log.debug(
                    f"{argv.node_name} 节点 OCR 识别的礼物数量差值过大 diff_number={diff_number} diff_gift_count={diff_gift_count[reco_id]}"
                )

        # 9) 判断值
        diff_sum = sum(values.diff_gift_count.values())
        if diff_sum >= 3:
            log.debug(
                f"{argv.node_name} 节点 OCR 识别的礼物数量差值大于等于3 diff_sum={diff_sum}"
            )
            values.current_task_id = None
            return DEFAULT_HIT_BOX

        return None
