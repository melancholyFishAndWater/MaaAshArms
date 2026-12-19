"""纯逻辑的 ROI 度量：不依赖 matplotlib / numpy。

`plot_lines.py` 与 `cost.py` 从这里取 `wh` / `det_size` / `det_input` /
`median_by_x` / `MAX_ROI_AREA`；`selftest` 只 import 本模块与 `cost`，
因此在没装 matplotlib 的 `.venv` 里也能跑完自检。
"""

from __future__ import annotations

import math
import re
import statistics


# 画面默认/上限 1280×720；ROI 不能超过整帧，所以面积轴封顶 92.16 万 px²。
MAX_ROI_AREA = 1280 * 720 / 1e4


def wh(name: str) -> tuple[int, int]:
    """从 `...-<宽>x<高>` 形式的案例名里取出像素宽高。"""
    match = re.search(r"(\d+)x(\d+)$", name)
    if not match:
        raise ValueError(name)
    return int(match.group(1)), int(match.group(2))


def det_size(width: int, height: int) -> tuple[int, int]:
    """OCR det 输入尺寸：等比缩到最大边 ≤960，再按 32 对齐。"""
    scale = min(1.0, 960.0 / max(width, height))
    return (int(math.ceil(width * scale / 32)) * 32,
            int(math.ceil(height * scale / 32)) * 32)


def det_input(width: int, height: int) -> int:
    """OCR det 的输入像素：`det_size` 的宽×高。"""
    det_w, det_h = det_size(width, height)
    return det_w * det_h


def median_by_x(data) -> list[tuple[float, float]]:
    """同一 x（面积/宽高比）有多个 ROI 时取中位，避免折线在重复 x 处锯齿。"""
    buckets: dict[float, list[float]] = {}
    for x, y in data:
        buckets.setdefault(round(x, 3), []).append(y)
    return sorted((x, float(statistics.median(v))) for x, v in buckets.items())
