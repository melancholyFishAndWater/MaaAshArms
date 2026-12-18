"""Combined charts for comparison: several regions sit next to each other in one PNG.

  compare-tm.png           TemplateMatch: ROI area + green_mask
  compare-ocr.png          OCR det+rec: full / unsat / sat / det-input (2x2)
  compare-onlyrec.png      only_rec: ROI area + aspect ratio
  compare-recognizers.png  the three recognizers on one log-log axes

    python .agents/tools/recognition-cost/plot_compare.py
"""

from __future__ import annotations


import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from .plot_lines import (C_OCR, C_ONLY, C_TM, CHART_DIR, MAX_ROI_AREA,
                         OCR, TM, cases, median_by_x, points)

SHORT_AREA = "ROI 面积（万 px²）"
CAP_NOTE = "ROI 上限/默认 = 1280×720（92.16 万 px²）；det 输入上限 = 960×544（52.2 万 px²）。"


def tm_green_pairs() -> dict[tuple[int, int], dict[str, float]]:
    from .plot_lines import wh

    pairs: dict[tuple[int, int], dict[str, float]] = {}
    for name, case in TM["green"].items():
        w, h = wh(name.split("-")[-1])
        pairs.setdefault((w, h), {})["on" if "on" in name else "off"] = float(case["cost"]["median"])
    return pairs


def chart_tm() -> None:
    fig, (a, b) = plt.subplots(1, 2, figsize=(12.6, 4.7))
    xs, ys = zip(*median_by_x(points(TM["roi"])))
    a.plot(xs, ys, "-o", color=C_TM, lw=1.8, ms=5, clip_on=False)
    k, c0 = np.polyfit(xs, ys, 1)
    xf = np.linspace(0, MAX_ROI_AREA, 50)
    a.plot(xf, k * xf + c0, "--", color=C_TM, lw=1.1)
    a.annotate("512²=36 ms", xy=(26.2, 36), xytext=(42, 20),
               arrowprops={"arrowstyle": "->", "color": C_TM, "lw": 0.9}, color=C_TM, fontsize=9)
    a.annotate("整帧 921,600 px²=107 ms", xy=(92.0, 107), xytext=(52, 84),
               arrowprops={"arrowstyle": "->", "color": C_TM, "lw": 0.9}, color=C_TM, fontsize=9,
               annotation_clip=False)
    a.set_xlim(0, MAX_ROI_AREA)
    a.set_ylim(0, 122)
    a.set_xlabel(SHORT_AREA)
    a.set_ylabel("单次识别 cost（ms）")
    a.set_title("TemplateMatch：线性于面积，无饱和", fontsize=11)
    a.text(0.03, 0.96, "1.20 ms / 万 px²；R²=0.992", transform=a.transAxes, va="top", fontsize=9)

    pairs = tm_green_pairs()
    areas = sorted(pairs)
    ax = np.array([w * h / 1e4 for w, h in areas])
    b.plot(ax, [pairs[p]["off"] for p in areas], "-o", color=C_TM, lw=1.8, ms=5,
           label="green_mask=false", clip_on=False)
    b.plot(ax, [pairs[p]["on"] for p in areas], "-s", color=C_OCR, lw=1.8, ms=5,
           label="green_mask=true", clip_on=False)
    for p in areas:
        b.annotate(f"×{pairs[p]['on'] / pairs[p]['off']:.1f}", xy=(p[0] * p[1] / 1e4, pairs[p]["on"]),
                   xytext=(0, 8), textcoords="offset points", ha="center", fontsize=9, color=C_OCR)
    b.set_xlim(0, MAX_ROI_AREA)
    b.set_ylim(0, 430)
    b.set_xlabel(SHORT_AREA)
    b.set_ylabel("单次识别 cost（ms）")
    b.set_title("green_mask=true：×3.5–4.6，斜率同倍放大", fontsize=11)
    b.legend(loc="upper left", fontsize=9)

    fig.suptitle("TemplateMatch：ROI 面积与 green_mask 的对照", fontsize=13)
    fig.text(0.01, 0.005, CAP_NOTE, fontsize=8, color="#555555")
    fig.tight_layout(rect=(0, 0.035, 1, 0.94))
    out = CHART_DIR / "compare-tm.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


def chart_ocr() -> None:
    fig, axes = plt.subplots(2, 2, figsize=(12.8, 8.2))
    (full, small), (large, detax) = axes

    scan = cases(OCR["scan_detrec"])
    sat = cases(OCR["sat"])
    unsat = [c for c in scan if max(c["w"], c["h"]) <= 960]
    plateau = [c for c in sat if c["cost"] > 1000]
    dip = [c for c in sat if c["cost"] <= 1000]

    # 1) full
    rise = unsat + [plateau[0]]
    full.plot([c["area"] for c in rise], [c["cost"] for c in rise], "-o", color=C_OCR, lw=1.8,
              ms=5, label="未饱和", clip_on=False)
    full.plot([c["area"] for c in plateau], [c["cost"] for c in plateau], "-s", color=C_OCR,
              lw=1.8, ms=5, label="饱和平台", clip_on=False)
    full.plot([c["area"] for c in dip], [c["cost"] for c in dip], "o", ms=8, mfc="white",
              mec=C_OCR, color=C_OCR, label="960×416", clip_on=False)
    full.axvspan(40, MAX_ROI_AREA, color=C_OCR, alpha=0.06)
    full.set_xlim(0, MAX_ROI_AREA)
    full.set_ylim(0, 1250)
    full.set_xlabel(SHORT_AREA)
    full.set_ylabel("cost（ms）")
    full.set_title("① 整段：先涨后饱和", fontsize=11)
    full.legend(loc="lower right", fontsize=8)

    # 2) small
    xs = np.array([c["area"] for c in unsat])
    ys = np.array([c["cost"] for c in unsat])
    small.plot(xs, ys, "-o", color=C_OCR, lw=1.8, ms=5)
    k, b0 = np.polyfit(xs, ys, 1)
    xf = np.linspace(0, xs.max() * 1.04, 40)
    small.plot(xf, k * xf + b0, "--", color=C_OCR, lw=1.1)
    for c in unsat:
        small.annotate(f"{c['cost']:.0f}", xy=(c["area"], c["cost"]), xytext=(0, 6),
                       textcoords="offset points", ha="center", fontsize=8, color=C_OCR)
    small.set_xlim(0, 33)
    small.set_ylim(0, 740)
    small.set_xlabel(SHORT_AREA)
    small.set_ylabel("cost（ms）")
    small.set_title("② 未饱和段：直线 21 ms / 万 px²", fontsize=11)

    # 3) large
    large.plot([c["area"] for c in plateau], [c["cost"] for c in plateau], "-s", color=C_OCR,
               lw=1.8, ms=6, label="960×544 平台", clip_on=False)
    large.plot([c["area"] for c in dip], [c["cost"] for c in dip], "o", ms=9, mfc="white",
               mec=C_OCR, label="960×416", clip_on=False)
    large.axhline(float(np.mean([c["cost"] for c in plateau])), ls="--", color=C_OCR, lw=1.0)
    large.annotate("面积 +78%，cost 只差 1.5%\n867 ms 例外：det 输入更小",
                   xy=(dip[0]["area"], dip[0]["cost"]), xytext=(50, 900),
                   arrowprops={"arrowstyle": "->", "color": C_OCR, "lw": 0.9},
                   color=C_OCR, fontsize=9)
    large.set_xlim(40, MAX_ROI_AREA)
    large.set_ylim(600, 1300)
    large.set_xlabel(SHORT_AREA)
    large.set_ylabel("cost（ms）")
    large.set_title("③ 饱和段放大：平台 ≈1112 ms", fontsize=11)
    large.legend(loc="lower left", fontsize=8)

    # 4) det input
    seen: set[tuple[int, int]] = set()
    data = []
    for group in ("scan_detrec", "sat"):
        for c in cases(OCR[group]):
            key = (c["w"], c["h"])
            if key in seen:
                continue
            seen.add(key)
            data.append((c["det"] / 1e4, c["cost"]))
    data.sort()
    xs, ys = zip(*data)
    xf = np.linspace(0, max(xs) * 1.05, 40)
    k, b0 = np.polyfit(xs, ys, 1)
    detax.plot(xs, ys, "-o", color=C_OCR, lw=1.8, ms=5)
    detax.plot(xf, k * xf + b0, "--", color=C_OCR, lw=1.1)
    detax.set_xlim(0, 53)
    detax.set_ylim(0, 1250)
    detax.set_xlabel("det 输入面积（万 px²，上限 52.2 万）")
    detax.set_ylabel("cost（ms）")
    detax.set_title("④ 换成 det 输入面积：一条直线（R²=0.9996）", fontsize=11)

    fig.suptitle("OCR 检测+识别：ROI 面积的整段、未饱和、饱和与 det 输入口径", fontsize=13)
    fig.text(0.01, 0.005, CAP_NOTE, fontsize=8, color="#555555")
    fig.tight_layout(rect=(0, 0.035, 1, 0.95))
    out = CHART_DIR / "compare-ocr.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


def chart_onlyrec() -> None:
    fig, (a, b) = plt.subplots(1, 2, figsize=(12.6, 4.7))

    xs, ys = zip(*points(OCR["scan_onlyrec"]))
    a.plot(xs, ys, "-o", color=C_ONLY, lw=1.8, ms=5, clip_on=False)
    a.axhline(float(np.median(ys)), ls="--", color=C_ONLY, lw=1.0)
    a.set_xlim(0, MAX_ROI_AREA)
    a.set_ylim(0, 40)
    a.set_xlabel(SHORT_AREA)
    a.set_ylabel("cost（ms）")
    a.set_title("面积 6.9k→921.6k px²：18–19 ms 不变", fontsize=11)
    a.text(0.03, 0.96, "整块 ROI 当一行；输入恒 3×48×319", transform=a.transAxes, va="top", fontsize=9)

    def ratio(group: str):
        return [(c["w"] / c["h"], c["cost"]) for c in cases(OCR[group])]

    aspect = median_by_x(ratio("aspect"))
    width = ratio("width")
    height = ratio("height")
    b.plot(*zip(*aspect), "-o", color=C_ONLY, lw=1.8, ms=5, label="宽高比扫描（高 48 px）")
    b.plot(*zip(*width), "s", ms=5, mfc="none", mec=C_ONLY, label="只改宽（高 96 px）")
    b.plot(*zip(*height), "^", ms=5, mfc="none", mec=C_ONLY, label="只改高（宽 256 px）")
    b.axvline(319 / 48, ls=":", color="#444444", lw=1.0)
    b.axhline(19, ls="--", color=C_ONLY, lw=0.9)
    b.set_xlim(0, 14)
    b.set_ylim(15, 45)
    b.set_xlabel("ROI 宽高比 w/h")
    b.set_ylabel("cost（ms）")
    b.set_title("拐点 6.65：之后 0.068 ms / 输入宽 px", fontsize=11)
    b.annotate("≤6.65：恒 319 宽\n≈19 ms", xy=(2.4, 22), fontsize=9, color=C_ONLY)
    b.legend(loc="lower right", fontsize=8)

    fig.suptitle("OCR only_rec：面积无关，宽高比决定成本", fontsize=13)
    fig.text(0.01, 0.005, CAP_NOTE, fontsize=8, color="#555555")
    fig.tight_layout(rect=(0, 0.035, 1, 0.94))
    out = CHART_DIR / "compare-onlyrec.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


def chart_recognizers() -> None:
    fig, ax = plt.subplots(figsize=(9.4, 5.6))
    # points()/cases() 的横坐标是「万 px²」，这张图统一用 px²
    tm = [(a * 1e4, c) for a, c in points(TM["roi"]) if c > 0]  # log 轴画不了 cost=0
    only = [(a * 1e4, c) for a, c in points(OCR["scan_onlyrec"])]
    detrec = [(c["area"] * 1e4, c["cost"]) for c in cases(OCR["scan_detrec"])]
    detrec += [(c["area"] * 1e4, c["cost"]) for c in cases(OCR["sat"])]
    detrec = sorted({(round(a, 3), c) for a, c in detrec})

    ax.loglog(*zip(*tm), "-o", color=C_TM, ms=5, lw=1.4, label="TemplateMatch", clip_on=False)
    ax.loglog(*zip(*detrec), "-s", color=C_OCR, ms=5, lw=1.4, label="OCR 检测+识别", clip_on=False)
    ax.loglog(*zip(*only), "-^", color=C_ONLY, ms=6, lw=1.4, label="OCR only_rec", clip_on=False)
    ax.loglog([5.2e5, 1.0e6], [1110, 1110], ":", color=C_OCR, lw=1.2)
    ax.loglog([1e4, 9.2e5], [19, 19], ":", color=C_ONLY, lw=1.2)

    ax.set_xlabel("ROI 面积（px²，log；上限 1280×720）")
    ax.set_ylabel("单次识别 cost（ms，log）")
    ax.set_title("三种识别对 ROI 面积的缩放（log-log）")
    ax.text(3.6e3, 190, "TemplateMatch\n斜率≈1（线性，无饱和）", color=C_TM, fontsize=9)
    ax.text(2.4e4, 1800, "OCR det+rec\n长边 960 后持平\n+20 ms/行", color=C_OCR, fontsize=9)
    ax.text(1.0e4, 6.5, "only_rec\n面积无关", color=C_ONLY, fontsize=9)
    ax.legend(loc="lower right", fontsize=9)
    ax.grid(True, which="both", alpha=0.25)
    ax.set_ylim(0.8, 4000)
    ax.set_xlim(3e3, 1280 * 720)
    fig.text(0.01, 0.01, "线性坐标的分图见 charts/ 里的 tm-area / ocr-detrec-* / onlyrec-*。",
             fontsize=8, color="#555555")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    out = CHART_DIR / "compare-recognizers.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


def main() -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    chart_tm()
    chart_ocr()
    chart_onlyrec()
    chart_recognizers()


if __name__ == "__main__":
    main()
