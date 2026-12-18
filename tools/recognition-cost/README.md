# tools/recognition-cost —— 识别成本图表

把 `data/` 里的 JSON 快照渲染成识别成本研究用的 PNG（面积曲线、候选数曲线、识别类型对照）。纯离线、不连设备、不跑 MaaFW。

## 怎么用

```bash
# 全部图表 → temp/recognition-cost/charts/
python tools/recognition-cost/cli.py charts

# 只画某几组，或换输入/输出目录
python tools/recognition-cost/cli.py charts --only lines,counts
python tools/recognition-cost/cli.py charts --data-dir temp/recognition-cost/data --out-dir temp/recognition-cost/charts

# 纯逻辑自检（不写文件）
python tools/recognition-cost/cli.py selftest
```

`--only` 的组名：`lines` / `compare` / `counts` / `color` / `feature` / `nn`（默认全部）。

## 输入

`data/` 下的六份 JSON 是 2026-12-17 的离线基准快照（MaaFW v5.15.0、CPU、`CustomController` + 内存帧）：

| 文件 | 内容 | 来源实验 |
| --- | --- | --- |
| `tm_roi.json` | TemplateMatch 的 ROI 面积扫描、green_mask、模板尺寸 | `tm_roi` |
| `ocr_roi.json` | OCR det+rec / only_rec 的面积、宽度、高度、行数、aspect | `ocr_roi` |
| `counts_roi.json` | Template 候选图片数、OCR 候选词数 | `counts_roi` |
| `color_roi.json` | ColorMatch RGB/连域/HSV 的面积扫描 + TM 同 run 对照 | `color_roi` |
| `feature_roi.json` | FeatureMatch（SIFT）的 ROI 面积扫描 | `feature_roi` |
| `nn_roi.json` | NeuralNetworkClassify/Detect 的 ROI 面积扫描（最小 ONNX 模型） | `nn_roi` |

测量方法、样本量、公式与已知偏差见 [`docs/methodology.md`](docs/methodology.md)。数据是快照：**改图不改数据；要换数据得重跑对应实验**（实验脚本目前是一次性脚本，不在本工具内）。

## 输出

默认写到 `temp/recognition-cost/charts/`（`temp/` 在 `.gitignore`），共 19 张：

- `lines`：`tm-area` / `tm-green-mask` / `ocr-detrec-{full,small,large,detinput}` / `onlyrec-{area,aspect}`（8 张）
- `compare`：`compare-{tm,ocr,onlyrec,recognizers}`（4 张）
- `counts`：`counts-{tm-templates,ocr-words}` + `compare-counts`（3 张）
- `color`：`compare-color` + `color-roi`（2 张）
- `feature`：`feature-roi`（1 张）
- `nn`：`nn-roi`（1 张）

图轴约定：面积轴封顶 1280×720 = 92.16 万 px²；OCR 的 det 输入轴封顶 960×544 = 52.2 万 px²。

## 目录

```
tools/recognition-cost/
├── cli.py                # 统一入口（charts / selftest）
├── lib/
│   ├── plot_lines.py     # 单图：TM / OCR / only_rec
│   ├── plot_compare.py   # TM / OCR / only_rec 合并对照
│   ├── plot_counts.py    # 候选数量图
│   ├── plot_color.py     # ColorMatch 图
│   ├── plot_feature.py   # FeatureMatch 图
│   ├── plot_nn.py        # NN 图
│   └── selftest.py       # 纯逻辑自检
├── data/                 # 六份 JSON 快照
├── models/               # NN 基准用的最小 ONNX（tiny_cls / tiny_det）
└── docs/methodology.md   # 口径与偏差
```

改法约定见 [`AGENTS.md`](AGENTS.md)。
