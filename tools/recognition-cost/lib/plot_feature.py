"""FeatureMatch: cost vs ROI area (flat: detection runs on the full frame).

    python .agents/tools/recognition-cost/plot_feature.py
"""

from __future__ import annotations

import os
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("RECOGNITION_COST_DATA", str(HERE.parent / "data")))
CHART_DIR = Path(
    os.environ.get(
        "RECOGNITION_COST_CHARTS",
        str(HERE.parents[2] / "temp" / "recognition-cost" / "charts"),
    )
)

FEATURE = json.loads((DATA / "feature_roi.json").read_text(encoding="utf-8"))
C_FM = "#17becf"

plt.rcParams.update({
    "font.family": ["Microsoft YaHei", "SimHei", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "figure.dpi": 110,
    "savefig.dpi": 200,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "axes.spines.top": False,
    "axes.spines.right": False,
})

MAX_ROI_AREA = 1280 * 720 / 1e4


def points() -> list[tuple[float, float]]:
    out = []
    for key, case in FEATURE["cases"].items():
        m = re.search(r"(\d+)x(\d+)$", key)
        if m is None:
            continue
        w, h = int(m.group(1)), int(m.group(2))
        out.append((w * h / 1e4, float(case["cost_median"])))
    return sorted(out)


def main() -> None:
    pts = points()
    xs = np.array([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    k, b = np.polyfit(xs, ys, 1)

    fig, ax = plt.subplots(figsize=(8.8, 4.9))
    ax.plot(xs, ys, "-o", color=C_FM, lw=1.8, ms=6)
    ax.axhline(float(np.median(ys)), ls="--", color=C_FM, lw=1.0,
               label=f"中位 {np.median(ys):.0f} ms（面积翻 56 倍，只差 ±10%）")
    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, 1000)
    ax.set_xlabel("ROI 面积（万 px²；上限 1280×720 = 92.16 万）")
    ax.set_ylabel("单次识别 cost（ms）")
    ax.set_title("FeatureMatch（SIFT）：ROI 裁小不省时间——检测始终跑整帧", fontsize=11)
    ax.text(0.03, 0.96,
            "特征检测在整帧上做，ROI 只用于 mask（FeatureMatcher.cpp:60）\n"
            f"线性拟合斜率 {k:.2f} ms/万 px²，R²={1 - ((ys - (k * xs + b)) ** 2).sum() / ((ys - ys.mean()) ** 2).sum():.2f}（面积不是变量）",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.annotate("860", xy=(92.16, 860), xytext=(-4, 8), textcoords="offset points",
                ha="right", color=C_FM, fontsize=9)
    ax.legend(loc="lower right", fontsize=9)
    fig.tight_layout()
    out = CHART_DIR / "feature-roi.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


if __name__ == "__main__":
    main()
