"""NeuralNetworkClassify/Detect: cost vs ROI area (model input is fixed, ROI only resize).

    python .agents/tools/recognition-cost/plot_nn.py
"""

from __future__ import annotations

import os
import json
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

NN = json.loads((DATA / "nn_roi.json").read_text(encoding="utf-8"))
C_CLS = "#8c564b"
C_DET = "#e377c2"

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


def points(tag: str) -> list[tuple[float, float]]:
    out = []
    for key, case in NN["cases"].items():
        if f"nn-{tag}-" not in key:
            continue
        out.append((case["spec"]["area"] / 1e4, float(case["cost_median"])))
    return sorted(out)


def main() -> None:
    fig, ax = plt.subplots(figsize=(8.8, 4.9))
    for tag, color, label, marker in (
        ("classify", C_CLS, "NeuralNetworkClassify（输入 64×64）", "o"),
        ("detect", C_DET, "NeuralNetworkDetect（输入 640×640）", "s"),
    ):
        pts = points(tag)
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        ax.plot(xs, ys, f"-{marker}", color=color, lw=1.6, ms=5, label=label)
        k, _b = np.polyfit(xs, ys, 1)
        print(tag, "slope ms/万", round(k, 3))

    ax.set_xlim(0, MAX_ROI_AREA)
    ax.set_ylim(0, 25)
    ax.set_xlabel("ROI 面积（万 px²；上限 1280×720 = 92.16 万）")
    ax.set_ylabel("单次识别 cost（ms）")
    ax.set_title("NN 识别：ROI 面积几乎不影响（模型输入固定，ROI 只 resize）", fontsize=11)
    ax.text(0.03, 0.96,
            "classify 0–5 ms（中位 0–1，整毫秒截断）、detect 13–17 ms（中位 ≈15.5）；\n"
            "绝对 ms 只代表最小 ONNX 模型 + ORT/resize 开销\n"
            "真实模型（YOLOv8n 等）的推理成本按模型本身另算，但「ROI 不是变量」这一点不变",
            transform=ax.transAxes, va="top", fontsize=9)
    ax.legend(loc="lower right", fontsize=9)
    fig.tight_layout()
    out = CHART_DIR / "nn-roi.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out, out.stat().st_size)


if __name__ == "__main__":
    main()
