"""ColorMatch cost vs ROI area (plus the same-run TemplateMatch control).

  color-roi.png      ColorMatch A/B/C: cost vs ROI area
  compare-color.png  left: ColorMatch variants; right: TM control vs Color A (log-y)

    python .agents/tools/recognition-cost/plot_color.py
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

COLOR = json.loads((DATA / "color_roi.json").read_text(encoding="utf-8"))
C_A = "#d62728"
C_B = "#ff7f0e"
C_C = "#9467bd"
C_TM = "#1f77b4"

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
AREA_LABEL = "ROI 面积（万 px²；上限 1280×720 = 92.16 万）"


def points(group: str) -> list[tuple[float, float]]:
    out = []
    for key, case in COLOR[group].items():
        m = re.search(r"(\d+)x(\d+)$", key)
        if m is None:
            continue
        w, h = int(m.group(1)), int(m.group(2))
        out.append((w * h / 1e4, float(case["cost_median"])))
    return sorted(out)


def fit(pts):
    xs = np.array([p[0] for p in pts], dtype=float)
    ys = np.array([p[1] for p in pts], dtype=float)
    k, b = np.polyfit(xs, ys, 1)
    yhat = k * xs + b
    r2 = 1 - float(((ys - yhat) ** 2).sum()) / float(((ys - ys.mean()) ** 2).sum())
    return xs, ys, k, b, r2


def draw_color(ax) -> None:
    specs = [
        ("A", C_A, "A：RGB，connected=false"),
        ("B", C_B, "B：RGB，connected=true"),
        ("C", C_C, "C：HSV，connected=false"),
    ]
    for group, color, label in specs:
        pts = points(group)
        xs, ys, k, b, r2 = fit(pts)
        ax.plot(xs, ys, "-o", color=color, lw=1.6, ms=5,
                label=f"{label}（{k:.2f} ms/万）")
        xf = np.linspace(0, MAX_ROI_AREA, 40)
        ax.plot(xf, k * xf + b, "--", color=color, lw=0.9, alpha=0.6)
    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, 24)
    ax.set_xlabel(AREA_LABEL)
    ax.set_ylabel("单次识别 cost（ms）")
    ax.set_title("ColorMatch：线性于 ROI 面积、无饱和（100×100 绿块，512×512 ROI 基准）",
                 fontsize=11)
    ax.legend(loc="upper left", fontsize=8.5)


def main() -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(8.8, 4.9))
    draw_color(ax)
    fig.tight_layout()
    out = CHART_DIR / "color-roi.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)

    fig, (a, b) = plt.subplots(1, 2, figsize=(13.2, 4.8))
    draw_color(a)

    # 右：同 run 的 TemplateMatch 对照 + Color A（log-y，因为差 24 倍）
    tm = points("TM")
    txs, tys, tk, tb, tr2 = fit(tm)
    a_only = [(x, y) for x, y in points("A") if y > 0]
    ax2 = b
    ax2.plot(txs, tys, "-o", color=C_TM, lw=1.6, ms=6, label="TemplateMatch（40 px 模板）")
    ax2.plot([p[0] for p in a_only], [p[1] for p in a_only], "-s", color=C_A, ms=5, lw=1.6,
             label="ColorMatch A（RGB，不连域）")
    ax2.set_yscale("log")
    ax2.set_xlim(0, MAX_ROI_AREA)
    ax2.set_ylim(0.8, 400)
    ax2.set_xlabel(AREA_LABEL)
    ax2.set_ylabel("单次识别 cost（ms，log）")
    ax2.set_title("同 run 对照：TemplateMatch 约为 ColorMatch 的 24 倍", fontsize=11)
    ax2.text(0.03, 0.96, "整帧 1280×720：TM 287 ms / Color 12 ms", transform=ax2.transAxes,
             va="top", fontsize=8.5, color=C_TM)
    ax2.legend(loc="lower right", fontsize=8.5)

    fig.suptitle("颜色识别（ColorMatch）随 ROI 面积的变化 + 与 TemplateMatch 的同 run 对照",
                 fontsize=12.5)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    out = CHART_DIR / "compare-color.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


if __name__ == "__main__":
    main()
