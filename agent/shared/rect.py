"""坐标与命中框的搬运件。

回调返回的 box 是"识别成功"的唯一载体：返回非 None 即命中，返回 None 即未命中。
`DEFAULT_HIT_BOX` 就是给**不需要坐标**的节点（DirectHit 那类：只判"到这一步了"）当返回值用的，
全仓库共用同一个列表对象。

放在 agent/shared/ 下靠 agent/main.py 把它注入 sys.path 后按顶层名导入（`from rect import ...`）：
共享件被顶层模块与 shared/ 内的模块同时消费，写 `shared.rect` 会另起一份模块对象。
"""

from maa.context import RecognitionDetail
from maa.define import Rect

# 默认hit box 仅用于不需要坐标的节点
DEFAULT_HIT_BOX = [0] * 4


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


def to_tuple(arr: Rect | list[int]) -> tuple[int, int, int, int]:
    """
    将 Rect 或一段长度至少为 4 的列表转换为长度为 4 的元组。

    Args:
        arr (Rect | list[int]): 长度至少为 4 的列表或 Rect。

    Returns:
        tuple[int, int, int, int]: 长度为 4 的元组。
    """
    return (arr[0], arr[1], arr[2], arr[3])


def is_hit(detail: RecognitionDetail | None) -> bool:
    return detail is not None and detail.hit
