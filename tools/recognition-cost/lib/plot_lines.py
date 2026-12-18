"""Line charts for the ROI-scaling study (x = ROI size, y = single-recognition cost).

Each chart is its own file so steep and flat regions can use their own axes:
  tm-area, tm-green-mask, ocr-detrec-full, ocr-detrec-small, ocr-detrec-large,
  ocr-detrec-detinput, onlyrec-area, onlyrec-aspect

Inputs: data/tm_roi.json, data/ocr_roi.json
Output: ../../evidence/recognition-cost/charts/*.png

    python .agents/tools/recognition-cost/plot_lines.py
"""

from __future__ import annotations

import os
import json
import math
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

TM = json.loads((DATA / "tm_roi.json").read_text(encoding="utf-8"))
OCR = json.loads((DATA / "ocr_roi.json").read_text(encoding="utf-8"))

C_TM = "#1f77b4"
C_OCR = "#d62728"
C_ONLY = "#2ca02c"

# 画面默认/上限 1280×720；ROI 不能超过整帧，所以面积轴封顶 92.16 万 px²。
MAX_ROI_AREA = 1280 * 720 / 1e4
AREA_LABEL = "ROI 面积（万 px²；上限 1280×720 = 92.16 万）"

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


def wh(name: str) -> tuple[int, int]:
    m = re.search(r"(\d+)x(\d+)$", name)
    if not m:
        raise ValueError(name)
    return int(m.group(1)), int(m.group(2))


def points(cases: dict) -> list[tuple[float, float]]:
    out = []
    for name, case in cases.items():
        if not isinstance(case, dict) or not case.get("cost"):
            continue
        w, h = wh(name)
        out.append((w * h / 1e4, float(case["cost"]["median"])))
    return sorted(out)


def det_input(w: int, h: int) -> float:
    r = min(1.0, 960.0 / max(w, h))
    return (int(math.ceil(w * r / 32)) * 32) * (int(math.ceil(h * r / 32)) * 32)


def cases(group: dict) -> list[dict]:
    out = []
    for name, case in group.items():
        if not isinstance(case, dict) or not case.get("cost"):
            continue
        w, h = wh(name)
        out.append({"w": w, "h": h, "area": w * h / 1e4,
                    "cost": float(case["cost"]["median"]), "det": det_input(w, h)})
    return sorted(out, key=lambda c: c["area"])


def save(fig, name: str, x: str, y: str, title: str) -> None:
    fig.supxlabel(x, fontsize=10)
    fig.supylabel(y, fontsize=10)
    fig.suptitle(title, fontsize=12)
    fig.tight_layout(rect=(0.02, 0.02, 1, 0.95))
    out = CHART_DIR / f"{name}.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size, "bytes")


def xy(data) -> tuple[np.ndarray, np.ndarray]:
    xs = np.array([p[0] for p in data], dtype=float)
    ys = np.array([p[1] for p in data], dtype=float)
    return xs, ys


def median_by_x(data) -> list[tuple[float, float]]:
    """同一 x（面积/宽高比）有多个 ROI 时取中位，避免折线在重复 x 处锯齿。"""
    buckets: dict[float, list[float]] = {}
    for x, y in data:
        buckets.setdefault(round(x, 3), []).append(y)
    return sorted((x, float(np.median(v))) for x, v in buckets.items())


def tm_area() -> None:
    xs, ys = xy(median_by_x(points(TM["roi"])))
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(xs, ys, "-o", color=C_TM, lw=1.8, ms=6, label="实测（15 次中位）", clip_on=False)
    k, b = np.polyfit(xs, ys, 1)
    xf = np.linspace(0, MAX_ROI_AREA, 50)
    ax.plot(xf, k * xf + b, "--", color=C_TM, lw=1.2, label=f"线性拟合 {k:.2f} ms / 万 px²")
    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, ys.max() * 1.15)
    ax.annotate(f"512×512 = 36 ms", xy=(26.2, 36), xytext=(38, 22),
                arrowprops={"arrowstyle": "->", "color": C_TM, "lw": 1.0}, color=C_TM, fontsize=9)
    ax.annotate(f"整帧 921,600 px² = {ys.max():.0f} ms", xy=(92.0, ys.max()), xytext=(46, 88),
                arrowprops={"arrowstyle": "->", "color": C_TM, "lw": 1.0}, color=C_TM, fontsize=9,
                annotation_clip=False)
    ax.text(0.03, 0.96, "R²=0.992；无饱和，形状不影响（同面积条带差 ≤2 ms）",
            transform=ax.transAxes, va="top", fontsize=9.5)
    ax.legend(loc="lower right", fontsize=9)
    save(fig, "tm-area", AREA_LABEL, "单次识别 cost（ms）",
         "TemplateMatch：耗时随 ROI 面积线性增长")


def tm_green() -> None:
    pairs = {}
    for name, case in TM["green"].items():
        w, h = wh(name.split("-")[-1])
        pairs.setdefault((w, h), {})["on" if "on" in name else "off"] = float(case["cost"]["median"])
    areas = sorted(pairs)
    xs = np.array([w * h / 1e4 for w, h in areas])
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(xs, [pairs[p]["off"] for p in areas], "-o", color=C_TM, lw=1.8, ms=6,
            label="green_mask=false", clip_on=False)
    ax.plot(xs, [pairs[p]["on"] for p in areas], "-s", color=C_OCR, lw=1.8, ms=6,
            label="green_mask=true", clip_on=False)
    for p in areas:
        ax.annotate(f"×{pairs[p]['on'] / pairs[p]['off']:.1f}", xy=(p[0] * p[1] / 1e4, pairs[p]["on"]),
                    xytext=(0, 9), textcoords="offset points", ha="center", fontsize=9, color=C_OCR)
    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, max(pairs[p]["on"] for p in areas) * 1.18)
    ax.text(0.03, 0.96, "开 green_mask 后整体 ×3.5–4.6，斜率同倍放大（不是免费功能）",
            transform=ax.transAxes, va="top", fontsize=9.5)
    ax.legend(loc="lower right", fontsize=9)
    save(fig, "tm-green-mask", AREA_LABEL, "单次识别 cost（ms）",
         "TemplateMatch：green_mask 的倍数开销")


def ocr_detrec_full() -> None:
    scan = cases(OCR["scan_detrec"])
    sat = cases(OCR["sat"])
    unsat = [c for c in scan if max(c["w"], c["h"]) <= 960]
    plateau = [c for c in sat if c["cost"] > 1000]
    dip = [c for c in sat if c["cost"] <= 1000]
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    rise = unsat + [plateau[0]]
    ax.plot([c["area"] for c in rise], [c["cost"] for c in rise], "-o", color=C_OCR,
            lw=1.8, ms=6, label="未饱和段（det 输入≈ROI 面积）", clip_on=False)
    ax.plot([c["area"] for c in plateau], [c["cost"] for c in plateau], "-s", color=C_OCR,
            lw=1.8, ms=6, label="饱和平台（det 960×544）", clip_on=False)
    ax.plot([c["area"] for c in dip], [c["cost"] for c in dip], "o", ms=8, mfc="white",
            mec=C_OCR, color=C_OCR, clip_on=False,
            label="1280×540（det 960×416）")
    ax.axvspan(33, MAX_ROI_AREA, color=C_OCR, alpha=0.06)
    ax.annotate("长边 ≥960 后\ndet 输入锁定 960×544\n（52.2 万 px）",
                xy=(plateau[0]["area"], plateau[0]["cost"]), xytext=(36, 500),
                arrowprops={"arrowstyle": "->", "color": C_OCR, "lw": 1.0}, color=C_OCR, fontsize=9)
    ax.annotate("1280×540：det 输入 960×416 → 867 ms\n（ROI 面积更大反而更快）",
                xy=(dip[0]["area"], dip[0]["cost"]), xytext=(38, 250),
                arrowprops={"arrowstyle": "->", "color": C_OCR, "lw": 1.0}, color=C_OCR, fontsize=9)
    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, 1250)
    ax.text(0.03, 0.96, "成本 = 15 ms + 2.1 ms/万 det px + 20 ms × 行数；阴影段为饱和区",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower right", fontsize=8.5)
    save(fig, "ocr-detrec-full", AREA_LABEL, "单次识别 cost（ms）",
         "OCR 检测+识别：先涨后饱和（整段）")


def ocr_detrec_small() -> None:
    unsat = [c for c in cases(OCR["scan_detrec"]) if max(c["w"], c["h"]) <= 960]
    xs = np.array([c["area"] for c in unsat])
    ys = np.array([c["cost"] for c in unsat])
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(xs, ys, "-o", color=C_OCR, lw=1.8, ms=6, label="实测（合成帧 1 行）")
    k, b = np.polyfit(xs, ys, 1)
    xf = np.linspace(0, xs.max() * 1.05, 50)
    ax.plot(xf, k * xf + b, "--", color=C_OCR, lw=1.2, label=f"线性拟合 {k:.1f} ms / 万 px²")
    for c in unsat:
        ax.annotate(f"{c['cost']:.0f}", xy=(c["area"], c["cost"]), xytext=(0, 7),
                    textcoords="offset points",
                    ha="center", fontsize=8.5, color=C_OCR)
    ax.set_xlim(0, xs.max() * 1.06)
    ax.set_ylim(0, ys.max() * 1.15)
    ax.text(0.03, 0.96, "这一段 ROI 长边 <960，det 输入≈ROI 面积，所以是直线（斜率≈21 ms/万 px²）",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower right", fontsize=9)
    save(fig, "ocr-detrec-small", "ROI 面积（万 px²）", "单次识别 cost（ms）",
         "OCR 检测+识别：未饱和段（长边 <960）")


def ocr_detrec_large() -> None:
    sat = points(OCR["sat"])
    plateau = [p for p in sat if p[1] > 1000]
    dip = [p for p in sat if p[1] <= 1000]
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(*xy(plateau), "-s", color=C_OCR, lw=1.8, ms=7, label="960×544（平台）", clip_on=False)
    ax.plot(*xy(dip), "o", ms=9, mfc="white", mec=C_OCR, label="960×416（例外）", clip_on=False)
    ax.axhline(float(np.mean([c for _, c in plateau])), ls="--", color=C_OCR, lw=1.0,
               label=f"平台均值 ≈{np.mean([c for _, c in plateau]):.0f} ms")
    ax.annotate("1280×540 的 det 输入只有 960×416\n→ 867 ms，比平台低 21%", xy=dip[0],
                xytext=(45, 950),
                arrowprops={"arrowstyle": "->", "color": C_OCR, "lw": 1.0}, color=C_OCR, fontsize=9)
    ax.set_xlim(40, MAX_ROI_AREA)
    ax.set_ylim(600, 1250)
    ax.text(0.03, 0.96, "ROI 面积从 51.8 万涨到 92.2 万（+78%），cost 只差 1.5%",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower left", fontsize=9)
    save(fig, "ocr-detrec-large", AREA_LABEL, "单次识别 cost（ms）",
         "OCR 检测+识别：饱和段放大（长边 ≥960）")


def ocr_detrec_detinput() -> None:
    data = []
    for name, case in (OCR["scan_detrec"] | OCR["sat"]).items():
        w, h = wh(name)
        data.append((det_input(w, h) / 1e4, float(case["cost"]["median"])))
    data.sort()
    xs, ys = xy(data)
    k, b = np.polyfit(xs, ys, 1)
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(xs, ys, "-o", color=C_OCR, lw=1.8, ms=6, label="11 个 ROI（7 scan + 4 sat）")
    xf = np.linspace(0, xs.max() * 1.05, 50)
    ax.plot(xf, k * xf + b, "--", color=C_OCR, lw=1.2, label=f"拟合 {k:.1f} ms / 万 det px")
    ax.set_xlim(0, 53)
    ax.set_ylim(0, ys.max() * 1.15)
    ax.text(0.03, 0.96, f"R²=0.9996；换到 det 输入面积后，饱和消失，变成一条直线",
            transform=ax.transAxes, va="top", fontsize=9.5)
    ax.legend(loc="lower right", fontsize=9)
    save(fig, "ocr-detrec-detinput",
         "det 输入面积（万 px²；上限 52.2 万 = 960×544）", "单次识别 cost（ms）",
         "OCR 检测+识别：按 det 输入面积计费")


def onlyrec_area() -> None:
    xs, ys = xy(points(OCR["scan_onlyrec"]))
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(xs, ys, "-o", color=C_ONLY, lw=1.8, ms=6, label="实测（15 次中位）", clip_on=False)
    ax.axhline(float(np.median(ys)), ls="--", color=C_ONLY, lw=1.0,
               label=f"中位 {np.median(ys):.1f} ms（面积差 91 倍，±1 ms）")
    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, 40)
    ax.text(0.03, 0.96, "only_rec 把整块 ROI 当一行：输入恒 3×48×319（aspect ≤6.65），面积不进成本",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower right", fontsize=9)
    save(fig, "onlyrec-area", AREA_LABEL, "单次识别 cost（ms）",
         "OCR only_rec：面积无关（≈19 ms）")


def onlyrec_aspect() -> None:
    def ratio(group: str) -> list[tuple[float, float]]:
        return [(c["w"] / c["h"], c["cost"]) for c in cases(OCR[group])]

    aspect = median_by_x(ratio("aspect"))
    width = ratio("width")
    height = ratio("height")
    fig, ax = plt.subplots(figsize=(8.6, 4.9))
    ax.plot(*xy(aspect), "-o", color=C_ONLY, lw=1.8, ms=6, label="宽高比扫描（高 48 px）")
    ax.plot(*xy(width), "s", ms=5, mfc="none", mec=C_ONLY, label="只改宽（高 96 px）")
    ax.plot(*xy(height), "^", ms=5, mfc="none", mec=C_ONLY, label="只改高（宽 256 px）")
    ax.axvline(319 / 48, ls=":", color="#444444", lw=1.0, label="拐点 aspect=319/48≈6.65")
    ax.axhline(19, ls="--", color=C_ONLY, lw=0.9)
    ax.set_xlim(0, 14)
    ax.set_ylim(15, 45)
    ax.annotate("≤6.65：输入宽恒 319\n≈19 ms，与 ROI 高度无关", xy=(4, 21), xytext=(1.0, 27),
                color=C_ONLY, fontsize=9)
    ax.annotate(">6.65：输入宽 = 48·aspect\n0.068 ms / 输入宽 px", xy=(12, 35), xytext=(5.0, 36),
                arrowprops={"arrowstyle": "->", "color": C_ONLY, "lw": 1.0},
                color=C_ONLY, fontsize=9)
    ax.legend(loc="lower right", fontsize=9)
    save(fig, "onlyrec-aspect", "ROI 宽高比 w/h", "单次识别 cost（ms）",
         "OCR only_rec：成本随宽高比，在 6.65 处拐弯")


def main() -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    tm_area()
    tm_green()
    ocr_detrec_full()
    ocr_detrec_small()
    ocr_detrec_large()
    ocr_detrec_detinput()
    onlyrec_area()
    onlyrec_aspect()


if __name__ == "__main__":
    main()
