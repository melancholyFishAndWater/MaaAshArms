"""坐标与命中框的搬运件。

回调返回的 box 是"识别成功"的唯一载体：返回非 None 即命中，返回 None 即未命中。
`DEFAULT_HIT_BOX` 就是给**不需要坐标**的节点（DirectHit 那类：只判"到这一步了"）当返回值用的，
全仓库共用同一个列表对象。

放在 agent/shared/ 下靠 agent/main.py 把它注入 sys.path 后按顶层名导入（`from rect import ...`）：
共享件被顶层模块与 shared/ 内的模块同时消费，写 `shared.rect` 会另起一份模块对象。
"""

from copy import deepcopy

from maa.define import Rect
from maa.agent.agent_server import AgentServer
from maa.context import NotificationType, RecognitionDetail
from maa.tasker import TaskerEventSink

from agentlog import log

# 默认hit box 仅用于不需要坐标的节点
DEFAULT_HIT_BOX = [0] * 4


# 快速计算偏移量
def offset(
    arr1: tuple[int, int, int, int] | Rect, arr2: tuple[int, int, int, int] | Rect
) -> tuple[int, int, int, int]:
    """
    快速计算坐标的偏移量

    Args:
        arr1 (tuple[int, int, int, int] | Rect): 基准区域
        arr2 (tuple[int, int, int, int] | Rect): 偏移

    Returns:
        tuple[int, int, int, int]: 目标区域
    """

    return (
        arr1[0] + arr2[0],
        arr1[1] + arr2[1],
        arr1[2] + arr2[2],
        arr1[3] + arr2[3],
    )


# 将 Rect 或列表转换为长度为 4 的元组
def to_tuple(arr: Rect | list[int]) -> tuple[int, int, int, int]:
    """
    将 Rect 或一段长度至少为 4 的列表转换为长度为 4 的元组。

    Args:
        arr (Rect | list[int]): 长度至少为 4 的列表或 Rect。

    Returns:
        tuple[int, int, int, int]: 长度为 4 的元组。
    """
    return (arr[0], arr[1], arr[2], arr[3])


# 快速判断识别结果是否命中
def is_hit(detail: RecognitionDetail | None) -> bool:
    return detail is not None and detail.hit


class BaseValues:
    """任务值对象的基类。

    子类用公共字段标注和类默认值描述可重置状态；首次创建单例时，这些默认值会
    复制为实例字段，后续读写都落在实例上。`log()` 输出当前实例的字段。
    """

    __instances = {}

    def __new__(cls, entry_: str | None = None):
        """
        注册一个 TaskerEventSink, 监听指定 entry 的识别失败事件
        若 entry_ 为 None, 则监听所有 entry 的识别失败事件

        Args:
            entry_ (str | None, optional): 绑定的任务名，只有第一次绑定生效. Defaults to None.
        """

        if cls not in cls.__instances:
            instance = super().__new__(cls)
            cls.__instances[cls] = instance
            for base in reversed(cls.__mro__):
                for name in getattr(base, "__annotations__", {}):
                    if name.startswith("_") or name not in vars(base):
                        continue
                    setattr(instance, name, deepcopy(vars(base)[name]))

            class t(TaskerEventSink):
                def on_tasker_task(self, tasker, noti_type, detail) -> None:
                    if noti_type == NotificationType.Failed and (
                        detail.entry == entry_ or entry_ is None
                    ):
                        cls.log()

            AgentServer.add_tasker_sink(t())
        elif entry_ is not None:
            log.ferror(f"{cls.__name__} 尝试绑定任务 {entry_} 失败")
        return cls.__instances[cls]

    @classmethod
    def log(cls):
        """debug 输出当前实例的字段"""
        log.debug(f"{vars(cls.__instances[cls])}")
