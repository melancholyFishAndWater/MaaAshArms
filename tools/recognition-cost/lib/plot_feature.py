"""FeatureMatch: cost vs ROI area and detector comparison.

检测在整帧上做，ROI 只做 mask；成本差主要来自检测器本身。

    python tools/recognition-cost/cli.py charts --only feature
"""

from __future__ import annotations

import json
import os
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
DETECTORS = ("SIFT", "ORB", "BRISK", "KAZE", "AKAZE")
DETECTOR_COLORS = {
    "SIFT": "#17becf",
    "ORB": "#ff7f0e",
    "BRISK": "#2ca02c",
    "KAZE": "#d62728",
    "AKAZE": "#9467bd",
}
FALLBACK_COLORS = ("#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#1f77b4")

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


def _detector(case: dict) -> str:
    value = str(case.get("spec", {}).get("detector", "SIFT")).upper()
    return "SIFT" if value in {"(DEFAULT)", "DEFAULT", ""} else value


def grouped_cases() -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for case in FEATURE["cases"].values():
        groups.setdefault(_detector(case), []).append(case)
    ordered: dict[str, list[dict]] = {}
    for detector in DETECTORS:
        if detector in groups:
            ordered[detector] = groups.pop(detector)
    for detector in sorted(groups):
        ordered[detector] = groups[detector]
    return ordered


def case_points(case: dict) -> tuple[float, float] | None:
    spec = case.get("spec", {})
    roi = spec.get("roi")
    if isinstance(roi, list) and len(roi) == 4:
        width, height = int(roi[2]), int(roi[3])
    else:
        match = re.search(r"(\d+)x(\d+)$", str(spec.get("case", "")))
        if match is None:
            return None
        width, height = int(match.group(1)), int(match.group(2))
    return width * height / 1e4, float(case["cost_median"])


def _meta_note() -> str:
    meta = FEATURE.get("meta", {})
    parts = []
    if meta.get("patch"):
        parts.append(f"模板 {meta['patch']}")
    if meta.get("ratio") is not None:
        parts.append(f"ratio={meta['ratio']}")
    if meta.get("maafw"):
        parts.append(str(meta["maafw"]))
    return "；".join(parts)


def chart_roi(groups: dict[str, list[dict]]) -> None:
    fig, ax = plt.subplots(figsize=(9.6, 5.2))
    max_y = 0.0
    for index, (detector, cases) in enumerate(groups.items()):
        pts = [point for case in cases if (point := case_points(case)) is not None]
        if not pts:
            continue
        pts.sort()
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        color = DETECTOR_COLORS.get(
            detector, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])
        ax.plot(xs, ys, "-o", color=color, lw=1.6, ms=5, label=detector, clip_on=False)
        max_y = max(max_y, float(ys.max()))

    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, max_y * 1.18 if max_y else 1.0)
    ax.set_xlabel("ROI 面积（万 px²；上限 1280×720 = 92.16 万）")
    ax.set_ylabel("单次识别 cost（ms）")
    ax.set_title("FeatureMatch 各检测器：ROI 面积曲线（检测始终跑整帧）", fontsize=11)
    ax.text(0.03, 0.96,
            "特征检测在整帧上做，ROI 只用于 mask（FeatureMatcher.cpp:60）\n"
            "成本差异来自检测器本身（同模板同 run）",
            transform=ax.transAxes, va="top", fontsize=9)
    note = _meta_note()
    if note:
        fig.text(0.01, 0.01, note, fontsize=8, color="#555555")
    ax.legend(loc="upper right", fontsize=9)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    out = CHART_DIR / "feature-roi.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


def chart_detectors(groups: dict[str, list[dict]]) -> None:
    stats: list[tuple[str, float, float, float, int]] = []
    for detector, cases in groups.items():
        values = [point[1] for case in cases if (point := case_points(case)) is not None]
        if values:
            stats.append((detector, float(np.median(values)),
                          min(values), max(values), len(values)))
    if not stats:
        return
    stats.sort(key=lambda item: item[1], reverse=True)

    fig, ax = plt.subplots(figsize=(8.8, 4.4))
    positions = np.arange(len(stats))
    colors = [
        DETECTOR_COLORS.get(item[0], FALLBACK_COLORS[index % len(FALLBACK_COLORS)])
        for index, item in enumerate(stats)
    ]
    ax.barh(positions, [item[1] for item in stats], color=colors, height=0.62)
    ax.set_yticks(positions, [item[0] for item in stats])
    ax.set_xlim(0, max(item[1] for item in stats) * 1.3)
    max_ms = max(item[1] for item in stats)
    for index, (_, median, minimum, maximum, count) in enumerate(stats):
        ax.text(median + max_ms * 0.015, index,
                f"{median:.0f} ms（{minimum:.0f}–{maximum:.0f} ms，{count} ROI）",
                va="center", fontsize=9)
    ax.set_xlabel("单次识别 cost 中位（ms，6 个 ROI）")
    ax.set_title("FeatureMatch 检测器成本：跨 6 个 ROI 中位（同模板同 run）", fontsize=11)
    note = _meta_note()
    if note:
        fig.text(0.01, 0.01, note, fontsize=8, color="#555555")
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    out = CHART_DIR / "feature-detectors.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


def main() -> None:
    groups = grouped_cases()
    chart_roi(groups)
    chart_detectors(groups)


if __name__ == "__main__":
    main()
