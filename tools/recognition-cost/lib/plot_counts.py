"""Charts for candidate-count scaling: Template templates-per-node and OCR candidate words.

  counts-tm-templates.png   TemplateMatch: cost vs number of template images
  counts-ocr-words.png      OCR: cost vs candidate words (two fixed ROI sizes)
  compare-counts.png        both panels side by side

    python .agents/tools/recognition-cost/plot_counts.py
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

COUNTS = json.loads((DATA / "counts_roi.json").read_text(encoding="utf-8"))
C_TM = "#1f77b4"
C_OCR = "#d62728"
C_OCR2 = "#ff7f0e"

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


def tm_points() -> list[tuple[int, float]]:
    out = []
    for key, case in COUNTS["A"].items():
        out.append((int(case["spec"]["template_count"]), float(case["cost_median"])))
    return sorted(out)


def ocr_groups() -> dict[tuple[int, int], list[tuple[int, float]]]:
    groups: dict[tuple[int, int], list[tuple[int, float]]] = {}
    for key, case in COUNTS["B"].items():
        m = re.search(r"ocr-words-(\d+)x(\d+)-(\d+)$", key)
        if m is None:
            continue
        w, h, n = (int(m.group(i)) for i in (1, 2, 3))
        groups.setdefault((w, h), []).append((n, float(case["cost_median"])))
    return {k: sorted(v) for k, v in groups.items()}


def plot_tm(ax) -> None:
    pts = tm_points()
    xs = np.array([p[0] for p in pts], dtype=float)
    ys = np.array([p[1] for p in pts], dtype=float)
    k, b = np.polyfit(xs, ys, 1)
    ax.plot(xs, ys, "-o", color=C_TM, lw=1.8, ms=6, label="实测（15 次中位）")
    xf = np.linspace(0, xs.max() * 1.05, 50)
    ax.plot(xf, k * xf + b, "--", color=C_TM, lw=1.2,
            label=f"拟合：{k:.1f} ms / 张（截距 {b:.1f} ms）")
    for x, y in pts:
        ax.annotate(f"{y:.0f}", xy=(x, y), xytext=(0, 7), textcoords="offset points",
                    ha="center", fontsize=8.5, color=C_TM)
    ax.set_xlim(0, xs.max() * 1.08)
    ax.set_ylim(0, ys.max() * 1.15)
    ax.set_xlabel("Template 候选图片数（同一节点的 template 列表）")
    ax.set_ylabel("单次识别 cost（ms）")
    ax.set_title("TemplateMatch：每多一张 40×40 模板 ≈38 ms（512×512 ROI）", fontsize=11)
    ax.text(0.03, 0.96, "线性 R²≈1；templates_.size() 与检出框数都等于 N",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower right", fontsize=9)


def plot_ocr(ax) -> None:
    groups = ocr_groups()
    colors = {(480, 280): C_OCR, (640, 360): C_OCR2}
    for (w, h), pts in groups.items():
        xs = np.array([p[0] for p in pts], dtype=float)
        ys = np.array([p[1] for p in pts], dtype=float)
        k, b = np.polyfit(xs, ys, 1)
        ax.plot(xs, ys, "-o", color=colors[(w, h)], lw=1.8, ms=6,
                label=f"ROI {w}×{h}：{b:.0f} + {k:.1f} ms/词")
        xf = np.linspace(0, xs.max() * 1.05, 50)
        ax.plot(xf, k * xf + b, "--", color=colors[(w, h)], lw=1.1)
    ax.axvspan(0, 4.2, color=C_OCR, alpha=0.05)
    ax.text(0.7, 24, "常见范围 ≤4 词", color=C_OCR, fontsize=9)
    ax.set_xlim(0, 6.6)
    ax.set_ylim(0, 650)
    ax.set_xlabel("单次 OCR 的候选词数（4 字/词、36 px，ROI 固定）")
    ax.set_ylabel("单次识别 cost（ms）")
    ax.set_title("OCR：det 底价固定，每多一个候选词 ≈20 ms rec", fontsize=11)
    ax.text(0.03, 0.96, "det 不随词数变：480×280 ≈282 ms、640×360 ≈470 ms",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower right", fontsize=8.5)


def main() -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    plot_tm(ax)
    fig.tight_layout()
    out = CHART_DIR / "counts-tm-templates.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)

    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    plot_ocr(ax)
    fig.tight_layout()
    out = CHART_DIR / "counts-ocr-words.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)

    fig, (a, b) = plt.subplots(1, 2, figsize=(13.2, 4.8))
    plot_tm(a)
    plot_ocr(b)
    fig.suptitle("候选数量 × 单次识别耗时（MaaFW v5.15.0，CPU，n=15 中位）", fontsize=13)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    out = CHART_DIR / "compare-counts.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


if __name__ == "__main__":
    main()
