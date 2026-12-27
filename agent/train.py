from __future__ import annotations

from re import fullmatch, search
from numpy import ndarray
from typing import Literal

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import (
    Context,
    JRecognitionType,
    JActionType,
    Rect,
    TemplateMatchResult,
    OCRResult,
)
from maa.pipeline import JStopTask, JTarget, JTemplateMatch, JOCR, JSwipe

from agentlog import log
from direct import ocr
from rect import DEFAULT_HIT_BOX, to_tuple, BaseValues
from params import parse_attach

_TrainStatus = Literal["acceptable", "rewardable", "busy"]

# 总路线
_ROUTE: dict[str, int] = {
    "荒原": 7,
    "沙漠": 6,
    "冰原": 6,
    "森丘": 6,
    "熔被": 6,
    "禁区": 6,
    "辐射区": 6,
    "遗迹": 6,
    "新大陆": 6,
}
# 总路线列表
_ROUTE_LIST: list[str] = list(_ROUTE.keys())
_PRIORITY_SLOTS = ("one", "two", "three", "four")


class _Values(BaseValues):
    # 列车状态列表
    train_list: list[_Train] = []
    # 当前路线名
    current_info_name: str = ""
    # 目标路线映射 路线名 -> 候选站号列表（兼容多选）
    targets: dict[str, list[int]] = {}
    # 不能接取的站点
    can_not_enter_number: int | None = None
    # 路线列表移动方向
    move_up: bool = True
    # 路线解锁状态
    route_status: dict[str, bool] = {}
    # 当前解锁状态所属任务
    route_status_task_id: int = -1


train = _Values("TaskTrain")


# 列车类
class _Train:
    def __init__(self, status: _TrainStatus, route: str | Literal["unknown"]) -> None:
        self.status: _TrainStatus = status
        self.route: str | Literal["unknown"] = route

    def __str__(self) -> str:
        return f"列车 id:{id(self)} 状态:{self.status} 路线:{self.route}"


# 移动火车路线列表
def _info_move(context: Context, start: int, end: int):
    r = context.run_action_direct(
        JActionType.Swipe,
        JSwipe(begin=(120, start, 10, 10), end=[(120, end, 10, 10)], duration=[1000]),
    )
    context.wait_freezes(200, box=(18, 103, 247, 595))
    return r


def _info_move_up(context: Context):
    return _info_move(context, 400, 300)


def _info_move_down(context: Context):
    return _info_move(context, 300, 400)


# 在列表顶部
def _in_info_top(context: Context, image: ndarray) -> bool:
    r = context.run_recognition_direct(
        JRecognitionType.OCR, JOCR(["荒原路线"], roi=(31, 147, 150, 49)), image
    )
    if r and r.hit:
        return True
    return False


# 在列表底部
def _in_info_bottom(context: Context, image: ndarray) -> bool:
    # 是否有未解锁路线
    locked_result = context.run_recognition_direct(
        JRecognitionType.TemplateMatch,
        JTemplateMatch(["Train/ArrowLocked.png"], roi=(177, 122, 79, 542)),
        image,
    )
    if locked_result and locked_result.hit:
        return True

    # 是否为最终路线
    last_result = context.run_recognition_direct(
        JRecognitionType.OCR,
        JOCR([_ROUTE_LIST[-1]], roi=(52, 563, 118, 73)),
        image,
    )
    if last_result and last_result.hit:
        return True
    return False


# 对指定区域识别列车派遣数 返回 tuple[已发车数, 上限, box] | None
def _get_train_status_number(
    context: Context, image: ndarray, roi: JTarget
) -> tuple[int, int, Rect | None] | None:
    r = context.run_recognition_direct(
        JRecognitionType.OCR,
        JOCR([r"\d/\d"], roi=roi),
        image,
    )
    if not r or not r.hit:
        return

    # 提取返回值
    ocr_r = r.best_result
    assert type(ocr_r) == OCRResult

    # 正则匹配并比较
    m = search(r"(\d)/(\d)", ocr_r.text)
    if not m:
        return
    return (int(m.group(1)), int(m.group(2)), r.box)


# ---------- Reco ----------


# 判断是否任务结束
@AgentServer.custom_recognition("TrainStopAllBusyReco")
class TrainStopAllBusyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 校验
        if len(train.train_list) == 0:
            log.debug(f"{argv.node_name} 警告 列车对象列表为空")
            return

        # 判断
        if all(i.status == "busy" for i in train.train_list):
            log.info(f"{len(train.train_list)}列列车忙碌，全部忙碌，任务结束")
            return DEFAULT_HIT_BOX


# 列车状态列表为空 显式失败，避免在 TrainBranchHome 空转
@AgentServer.custom_recognition("TrainStopStatusErrorReco")
class TrainStopStatusErrorReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if len(train.train_list) == 0:
            log.error(f"{argv.node_name} 列车状态列表为空，无法判断是否全部忙碌")
            return DEFAULT_HIT_BOX


# 若合金不足 返回box
@AgentServer.custom_recognition("TrainStopNoMetalReco")
class TrainStopNoMetalReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        node_name = argv.node_name

        ocr_1 = context.run_recognition_direct(
            JRecognitionType.OCR, JOCR([r"\d+"], roi=(682, 642, 62, 37)), argv.image
        )
        if ocr_1 is None or not ocr_1.hit:
            log.debug(f"{node_name} 识别发车消耗失败")
            return

        ocr_2 = context.run_recognition_direct(
            JRecognitionType.OCR, JOCR([r"\d+"], roi=(964, 11, 108, 42)), argv.image
        )
        if ocr_2 is None or not ocr_2.hit:
            log.debug(f"{node_name} 识别剩余金属失败")
            return

        b_ocr_1 = ocr_1.best_result
        b_ocr_2 = ocr_2.best_result
        assert type(b_ocr_1) == OCRResult
        assert type(b_ocr_2) == OCRResult
        i_ocr_1 = int(b_ocr_1.text)
        i_ocr_2 = int(b_ocr_2.text)

        log.debug(f"{node_name} 发车消耗/剩余消耗: {i_ocr_1}/{i_ocr_2}")
        if i_ocr_1 > i_ocr_2:
            return DEFAULT_HIT_BOX


# ---------- Action ----------


# 发车成功
@AgentServer.custom_action("TrainClickGoButtonSuccessAct")
class TrainClickGoButtonSuccessAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        if train.current_info_name not in _ROUTE:
            log.error(
                f"{argv.node_name} 发车后路线无效，无法登记: {train.current_info_name!r}"
            )
            return False

        # 校验当前路线是否发车
        is_busy = len(train.train_list) > 0 and any(
            i.status == "busy" and i.route == train.current_info_name
            for i in train.train_list
        )
        if is_busy:
            log.debug(f"{argv.node_name} 警告 列车对象列表中目标对象已发车")
            log.debug(f"{argv.node_name} {train.current_info_name} 已发车")

        first = next((i for i in train.train_list if i.status == "acceptable"), None)

        # 判断是否 None
        if first is None:
            log.debug(f"{argv.node_name} 警告 列车对象列表中无目标对象")
            first = _Train("busy", train.current_info_name)
            train.log()
            train.train_list.append(first)
        else:
            first.status = "busy"
            first.route = train.current_info_name

        log.info(f"路线 {train.current_info_name} 发车成功")
        return True


# 领取奖励成功
@AgentServer.custom_action("TrainGetRewardSuccessAct")
class TrainGetRewardSuccessAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        # # 1) 获取同名路线
        # first = next(
        #     (i for i in train.train_list if i.route == train.current_info_name),
        #     None,
        # )

        # 1) 获取第一个可领取路线
        # XXX 因为此时 current_info_name 被清空了，进入领取状态是模板直接匹配的
        first = next((i for i in train.train_list if i.status == "rewardable"), None)

        # 2) 校验和更新
        if first is None:
            # 初始化可能漏识别列车。领奖后可重新派遣，尚未选择新的路线。
            if len(train.train_list) >= 2:
                log.error(
                    f"{argv.node_name} 已有 {len(train.train_list)} 辆列车但无目标对象，无法补建"
                )
                train.log()
                return False
            log.debug(f"{argv.node_name} 未找到可领奖对象，补建一辆可派遣列车")
            train.train_list.append(_Train("acceptable", train.current_info_name))
        elif first.status == "acceptable":
            log.debug(f"{argv.node_name} 找到同名路线列车，但状态为 {first.status}")
        else:
            first.status = "acceptable"

        log.info("领取列车奖励成功")
        return True


# ----- Init -----


# 从一览页面获取列车状态并记录出发数，若非全部出发，则返回点击box
@AgentServer.custom_recognition("TrainProbeStatusReco")
class TrainProbeStatusReco(CustomRecognition):
    def append_train(
        self,
        context: Context,
        image: ndarray,
        roi: tuple[int, int, int, int],
        status: _TrainStatus,
    ):
        """识别路线名字，并添加列车到列表中

        Args:
            context (Context): 上下文
            image (ndarray): 图像
            roi (tuple[int, int, int, int]): roi
            status (_TrainStatus): 列车状态
        """

        name_result = ocr(
            context,
            JOCR(_ROUTE_LIST, roi=roi, roi_offset=(-150, -5, 57, 45)),
            image,
        )
        if name_result is None:
            log.warn(f"路线名识别失败，按 unknown 记录该 {status} 列车")
            train.train_list.append(_Train(status, "unknown"))
            return
        train.train_list.append(_Train(status, name_result.text.replace("路线", "")))

    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        # 提取变量
        node_name = argv.node_name
        train.targets.clear()
        train.current_info_name = ""
        train.move_up = True
        train.can_not_enter_number = None

        # 四个优先路线独立选填，不能把所有槽位都列为必填字段。
        try:
            attach = parse_attach(context, argv)
            if not isinstance(attach, dict):
                raise ValueError("attach 必须是对象")
        except Exception as e:
            log.warn(f"{node_name} 读取优先路线失败，使用默认路线: {e!r}")
            attach = {}

        for slot in _PRIORITY_SLOTS:
            field = f"level_{slot}"
            route = attach.get(field)
            if route is None:
                continue
            if not isinstance(route, str):
                log.warn(f"{node_name} 跳过 {field}：非法路线名 {route!r}")
                continue
            route = route.strip()
            if not route or route == f"{{{field}}}":
                continue
            route = route.replace("路线", "").strip()
            if route not in _ROUTE:
                log.warn(f"{node_name} 跳过 {field}：未知路线 {route!r}")
                continue

            # 兼容旧配置中的数字字符串，不把布尔值或小数转成站号。
            number = attach.get(f"{field}_number")
            if isinstance(number, str):
                number = number.strip()
                if number.isdecimal():
                    try:
                        number = int(number)
                    except ValueError:
                        log.warn(f"{node_name} 跳过 {field}：站号过长")
                        continue
            if type(number) is not int or not 1 <= number <= _ROUTE[route]:
                log.warn(
                    f"{node_name} 跳过 {field}：{route} 站号 {number!r} 无效，"
                    f"应为 1 至 {_ROUTE[route]}"
                )
                continue
            train.targets.setdefault(route, []).append(number)

        # 识别派遣数
        r = _get_train_status_number(context, argv.image, (331, 129, 60, 53))
        if r is None:
            log.debug(f"{node_name} 识别派遣数失败")
            return

        # 提取变量 min为未领取数+未完成数
        train.train_list = []
        max_ = r[1]

        # 识别未抵达列车
        busy_result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["Train/TrainPending.png"], roi=(41, 189, 319, 165)),
            argv.image,
        )
        if busy_result and busy_result.hit:
            # 若识别均忙 提前结束
            if len(busy_result.filtered_results) == max_:
                log.info("所有列车未抵达 任务结束")
                context.run_action_direct(JActionType.StopTask, JStopTask())
                return

            # 遍历添加列车
            for i in busy_result.filtered_results:
                assert type(i) == TemplateMatchResult
                self.append_train(context, argv.image, to_tuple(i.box), "busy")
        else:
            log.debug(f"{node_name} 识别未抵达列车失败")

        # 识别已抵达列车
        rewardable_result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(
                ["Train/TrainCompleted.png"],
                roi=(41, 189, 319, 165),
            ),
            argv.image,
        )
        if rewardable_result and rewardable_result.hit:
            # 遍历添加可领取列车
            for i in rewardable_result.filtered_results:
                assert type(i) == TemplateMatchResult
                self.append_train(context, argv.image, to_tuple(i.box), "rewardable")

        else:
            log.debug(f"{node_name} 识别已抵达列车失败")

        # 补充未出发列车
        for _ in range(max_ - len(train.train_list)):
            train.train_list.append(_Train("acceptable", "unknown"))

        # 获取识别结果
        t_a, t_b, t_r = 0, 0, 0
        for i in train.train_list:
            if i.status == "acceptable":
                t_a += 1
            elif i.status == "busy":
                t_b += 1
            else:
                t_r += 1
        log.debug(f"识别结果: 可接取数:{t_a}, 可领取数:{t_r}, 未抵达数:{t_b}")

        # 若识别到已抵达列车 则返回点击位置
        if not rewardable_result:
            log.debug(f"{node_name} 识别已抵达列车失败")
        elif rewardable_result.hit:
            return rewardable_result.box

        # 搜索 前往派遣 的box
        can_train_result = context.run_recognition_direct(
            JRecognitionType.TemplateMatch,
            JTemplateMatch(["Train/NoTrain.png"]),
            argv.image,
        )
        if not can_train_result:
            log.debug(f"{node_name} 识别前往派遣失败")
        elif can_train_result.hit:
            return can_train_result.box

        log.error(f"{node_name} 识别错误")
        train.log()


# ----- 接取页面 -----


# 返回目标STATION
@AgentServer.custom_recognition("TrainEnterFormationReco")
class TrainEnterFormationReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        import numpy as np
        from train_station import extract_station_digits

        node_name = argv.node_name
        train.can_not_enter_number = None
        if train.current_info_name not in _ROUTE:
            # 交给 TrainStopInvalidRoute 显式失败，不能继续上滑或使用旧站号。
            return None
        if (
            train.targets
            and train.current_info_name in train.targets.keys()
            and train.targets[train.current_info_name]
        ):
            target_numbers: list[int] = train.targets[train.current_info_name]
            log.debug(
                f"{node_name} 使用候选 {train.current_info_name}: {target_numbers}"
            )
        else:
            target_numbers: list[int] = [_ROUTE[train.current_info_name]]
            log.debug(
                f"{node_name} 使用备用 {train.current_info_name}: {target_numbers}"
            )

        # 1) 切分：拿到每张卡片的 (屏幕坐标 box, 黑字抹除后的灰度切图)
        crops = extract_station_digits(argv.image)

        # 站号, 屏幕box
        stations_set: set[int] = set()
        for box, view in crops:
            # 2) 灰度切图 (H, W) 转 3 通道 —— run_recognition_direct 要 (H, W, 3)
            img = np.stack([view] * 3, axis=2)

            # 3) only_rec=true：跳过检测，直接把 roi 区域当一行文本识别
            #    roi 必须精确到整张切图；expected 限定单个数字；threshold 收紧到 0.3
            r = context.run_recognition_direct(
                JRecognitionType.OCR,
                JOCR(
                    [r"\d"],
                    roi=(0, 0, view.shape[1], view.shape[0]),
                    only_rec=True,
                    threshold=0.3,
                ),
                img,
            )
            if r is None or not r.hit:
                log.debug(f"{node_name} 识别STATION数字失败")
                continue

            # 4) 取结果
            number = 0
            for i in r.filtered_results:
                if isinstance(i, OCRResult) and i.text.isdigit():
                    number = int(i.text)
                    stations_set.add(number)
                    break
            else:
                log.debug(f"{node_name} ocr识别数字失败")
                continue

            # 5) 比对数字是否匹配路线的第一个站点候选
            if number != target_numbers[0]:
                continue

            # 6) 识别发车按钮
            t_r = context.run_recognition_direct(
                JRecognitionType.TemplateMatch,
                JTemplateMatch(
                    ["Train/CanTrainButton.png"],
                    roi=box,
                    roi_offset=(511, -27, 75, 96),
                ),
                argv.image,
            )
            if t_r is None or not t_r.hit:
                log.debug(f"{node_name} 识别发车按钮失败")
                break

            return t_r.box

        # 7) 条件识别完成文字
        if len(stations_set) < 2:
            log.debug(f"{node_name} 识别数字不足2 跳过分析")
            return

        stations_list = sorted(stations_set)
        log.debug(f"{node_name} stations_list: {stations_list}")
        for i in range(len(stations_list) - 1):
            i_1 = stations_list[i]
            i_2 = stations_list[i + 1]

            if i_2 - i_1 == 1:
                log.debug(f"{node_name} 数字连续 跳过")
                continue
            elif i_2 - i_1 != 2:
                log.debug(f"{node_name} 数字不符合间隔 跳过: {i_2}/{i_1}")
                continue

            # 8) 数字不连续，尝试匹配可派遣次数
            ocr_r = context.run_recognition_direct(
                JRecognitionType.OCR,
                JOCR(["完成"], roi=(890, 178, 109, 479)),
                argv.image,
            )
            if ocr_r is None or not ocr_r.hit:
                log.debug(f"{node_name} 匹配文字 完成 失败")
                continue

            # 9) 赋值
            train.can_not_enter_number = i_2 - 1


@AgentServer.custom_recognition("TrainStopInvalidRouteReco")
class TrainStopInvalidRouteReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if train.current_info_name not in _ROUTE:
            log.error(f"{argv.node_name} 当前列车路线无效: {train.current_info_name!r}")
            return DEFAULT_HIT_BOX
        return None


# 若当前判断的目标路线无法发车 返回box
@AgentServer.custom_recognition("TrainProbeEnterFailedReco")
class TrainProbeEnterFailedReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        number = train.can_not_enter_number
        if number is None:
            return

        # INFO 先消费状态：即使 train.targets 里没有可直接删除的项，也本节点命中，
        # 否则 [JumpBack]TrainMoveUp 会无上限弹回 TrainBranchAcceptPage.next
        train.can_not_enter_number = None
        bucket = train.targets.get(train.current_info_name)
        if bucket is None:
            log.warn(
                f"{argv.node_name} {train.current_info_name} 不在优先路线配置中，跳过移除"
            )
        elif len(bucket) > 1:
            try:
                bucket.remove(number)
                log.debug(f"{argv.node_name} 将站点 {number} 设置为不可发车")
            except ValueError:
                log.warn(
                    f"{argv.node_name} 站点 {number} 不在 "
                    f"{train.current_info_name} 的候选 {bucket} 中"
                )
        else:
            train.targets.pop(train.current_info_name, None)
            log.debug(
                f"{argv.node_name} 移除 {train.current_info_name} 的唯一候选站点 {number}"
            )
        return DEFAULT_HIT_BOX


# ----- 领取 -----


# 判断是否可以领取火车奖励
@AgentServer.custom_recognition("TrainBranchRewardableReco")
class TrainBranchRewardableReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if any(i.status == "rewardable" for i in train.train_list):
            context.clear_hit_count("TrainInfoMover")
            return DEFAULT_HIT_BOX


# ----- 发车 -----


# 判断是否可以发车
@AgentServer.custom_recognition("TrainBranchAcceptableReco")
class TrainBranchAcceptableReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        if any(i.status != "busy" for i in train.train_list):
            train.current_info_name = ""
            context.clear_hit_count("TrainInfoMover")
            return DEFAULT_HIT_BOX


# 返回目标路线名称box 或 None
# 候选词数小于2则按解锁状态返回返回 优先最新路线
@AgentServer.custom_recognition("TrainProbeAcceptInfoButtonReco")
class TrainProbeAcceptInfoButtonReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> Rect | None:
        # 提取变量
        node_name = argv.node_name
        task_id = argv.task_detail.task_id
        if task_id != train.route_status_task_id:
            train.route_status_task_id = task_id
            train.route_status.clear()
            log.debug(f"{node_name} 新任务 {task_id}，清空路线解锁状态缓存")

        # 文字匹配
        r = context.run_recognition_direct(
            JRecognitionType.OCR, JOCR([r".+路线"], roi=(49, 125, 123, 505)), argv.image
        )
        if not r or not r.hit:
            log.debug(f"{node_name} 路线名称识别失败")
            return

        # 识别并记录当前画面路线解锁状态 若满足候选列表则返回box
        r_text: dict[str, Rect | None] = {}
        for i in r.filtered_results:
            # 提取变量
            assert type(i) == OCRResult
            m = fullmatch(r"(.+?)路线", i.text.strip())
            if m is None or m.group(1) not in _ROUTE:
                continue
            text = m.group(1)
            r_text[text] = i.box

            # 若没识别过此路线
            keys = train.route_status.keys()
            if text not in keys:
                # 识别路线是否解锁
                r2 = context.run_recognition_direct(
                    JRecognitionType.TemplateMatch,
                    JTemplateMatch(
                        ["Train/ArrowDart.png", "Train/ArrowLight.png"],
                        roi=to_tuple(i.box),
                        roi_offset=(127, -16, -40, 69),
                        method=10001,
                    ),
                    argv.image,
                )
                if r2 and r2.hit:
                    train.route_status[text] = True
                    log.debug(f"{node_name} 识别到路线 {text} 已解锁")
                elif r2 is not None:
                    # 没有匹配到箭头 尝试匹配锁的图片
                    r3 = context.run_recognition_direct(
                        JRecognitionType.TemplateMatch,
                        JTemplateMatch(
                            ["Train/ArrowLocked.png"],
                            roi=to_tuple(i.box),
                            roi_offset=(127, -16, -20, 65),
                            method=10001,
                        ),
                        argv.image,
                    )
                    if r3 and r3.hit:
                        train.route_status[text] = False
                        log.info(f"识别到路线 {text} 锁定")
                    else:
                        log.debug(f"{node_name} 失败路线锁定失败")
                else:
                    log.debug(f"{node_name} 识别路线箭头失败")

            # 若路线繁忙 跳过此路线
            if any(text in i.route and i.status == "busy" for i in train.train_list):
                log.debug(f"{node_name} 路线繁忙，跳过路线: {text}")
                continue

            # 若在候选词中 且 路线解锁 则 返回路线名称box
            if text in train.targets.keys():
                if text in train.route_status.keys() and train.route_status[text]:
                    log.info(f"选择候选关卡: {text}")
                    train.current_info_name = text
                    return i.box

        # 若候选词字典长度大于等于2 遍历
        if len(train.targets) >= 2:
            # 遍历列车列表 统计出可以派遣的路线数量
            count = 0
            for i in train.targets:
                if i in train.route_status:
                    if train.route_status[i]:
                        count += 1
                    continue
                else:
                    log.debug(f"{node_name} 路线 {i} 未识别，跳过使用备选候选词")
                    return None
            else:
                # 路线数量大于等于2，跳过使用候选
                if count >= 2:
                    log.debug(f"{node_name} 候选路线数量大于等于2, 跳过使用备选候选词")
                    return None

        # 有未识别状态的路线且不在列表底部：先让父节点继续滚动扫描
        unknown_routes = [
            i for i in reversed(_ROUTE.keys()) if i not in train.route_status
        ]
        if unknown_routes and not _in_info_bottom(context, argv.image):
            log.debug(f"{node_name} 路线状态未知，先滚动扫描: {unknown_routes}")
            return None

        # 依次匹配备选关卡
        for i in reversed(_ROUTE.keys()):

            # 未获得该路线状态 匹配下一个
            if i not in train.route_status.keys():
                log.debug(f"{node_name} 未获得路线 {i} 状态，跳过")
                continue

            # 路线未解锁 匹配下一个
            if not train.route_status[i]:
                log.debug(f"{node_name} 路线 {i} 未解锁，匹配下一个")
                continue

            # 路线正在忙碌 匹配下一个
            if any(j.status == "busy" and j.route == i for j in train.train_list):
                log.debug(f"{node_name} 路线 {i} 未抵达，匹配下一个")
                continue

            # 画面中有此路线 box
            if i in r_text.keys():
                train.current_info_name = i.replace("路线", "")
                log.debug(f"选择路线: {i}")
                return r_text[i]


# ----- 移动路线列表 -----


# 识别并修改移动方向
@AgentServer.custom_recognition("TrainInfoMoverReco")
class TrainInfoMoverReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        # 提取变量
        n_name = argv.node_name

        # 是否修改移动方向
        if _in_info_bottom(context, argv.image):
            log.debug(f"{n_name} 列车路线在底部，设置路线移动方向为下滑")
            train.move_up = False
        elif _in_info_top(context, argv.image):
            log.debug(f"{n_name} 列车路线在顶部，设置路线移动方向为上滑")
            train.move_up = True

        return DEFAULT_HIT_BOX


# 尝试移动列表
@AgentServer.custom_action("TrainInfoMoverAct")
class TrainInfoMoverAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        # 提取变量
        n_name = argv.node_name

        # 移动方向
        if train.move_up:
            r = _info_move_up(context)
            log.debug(f"{n_name} 上滑路线")
        else:
            r = _info_move_down(context)
            log.debug(f"{n_name} 下滑路线")

        context.wait_freezes(time=1000, box=(30, 450, 218, 181))

        return r is not None and r.success
