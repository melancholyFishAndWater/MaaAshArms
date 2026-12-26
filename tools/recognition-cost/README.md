# tools/recognition-cost —— 识别成本图表与估算

把 `data/` 里的 JSON 快照渲染成识别成本研究用的 PNG（面积曲线、候选数曲线、识别类型对照），
或按识别类型和 ROI 宽×高估算单次识别成本。纯离线、不连设备、不跑 MaaFW。

## 怎么用

```bash
# 全部图表 → temp/recognition-cost/charts/
python tools/recognition-cost/cli.py charts

# 只画某几组，或换输入/输出目录
python tools/recognition-cost/cli.py charts --only lines,counts
python tools/recognition-cost/cli.py charts --data-dir temp/recognition-cost/data --out-dir temp/recognition-cost/charts

# 纯逻辑自检（不写文件）
python tools/recognition-cost/cli.py selftest

# 按识别类型 + ROI 估算单次识别成本（ROI 支持 1280x720 与 1280*720）
python tools/recognition-cost/cli.py cost tm 1280x720
python tools/recognition-cost/cli.py cost tm 1280x720 --json
python tools/recognition-cost/cli.py cost ocr 1280*720 --lines 1
python tools/recognition-cost/cli.py cost tm 512x512 --templates 8
python tools/recognition-cost/cli.py cost ocr 1280x720 --words 4
python tools/recognition-cost/cli.py cost feature-orb 1280x720

# ROI 也可以直接传图片或图片文件夹（文件夹递归扫描）
python tools/recognition-cost/cli.py cost tm Base/HelpButton.png
python tools/recognition-cost/cli.py cost tm Base
python tools/recognition-cost/cli.py cost tm assets/resource/image/Base/BackButton.png
python tools/recognition-cost/cli.py cost tm assets/resource/image/Base
python tools/recognition-cost/cli.py cost tm D:/screenshots/2026-12-18.png
python tools/recognition-cost/cli.py cost tm D:/screenshots/
```

`--only` 的组名：`lines` / `compare` / `counts` / `color` / `feature` / `nn`（默认全部）。
空串或未知组会报参数错误；重复组按首次出现去重。`--data-dir` 不存在、不是目录或缺少所需 JSON 快照时也会给出明确错误。

## 按识别类型估算：`cost`

`cost <识别类型> <ROI面积>` 从同一份 JSON 快照拟合/取中位，输出单次识别 cost（不含派发、截图、动作）。

| 识别类型 | 简写（大小写、下划线不敏感） | 估算方式 |
| --- | --- | --- |
| TemplateMatch | `tm` / `template` / `template-match` / `tpl` / `tmpl` / `templ` | ROI 面积线性拟合（1.20 ms/万 px²） |
| TemplateMatch + green_mask | `tm-green` / `green` / `green-mask` / `tmg` | green_mask=true 四点线性拟合（4.27 ms/万 px²） |
| OCR det+rec | `ocr` / `detrec` / `det+rec` / `ocr-detrec` | det 输入面积拟合（21.01 ms/万 det px²）+ 20 ms/额外行或候选词 |
| OCR only_rec | `onlyrec` / `only-rec` / `only_rec` / `ocr-onlyrec` | aspect ≤6.65 取平台中位 18.5 ms；超过按 0.065 ms/输入宽 px |
| ColorMatch（RGB，不连域） | `color` / `colormatch` / `rgb` / `cm` | 0.131 ms/万 px²（`color_roi.json` fits.A） |
| ColorMatch（connected=true） | `color-connected` / `connected` / `color-b` / `cm-connected` | 0.231 ms/万 px²（fits.B） |
| ColorMatch（HSV） | `color-hsv` / `hsv` / `color-c` / `cm-hsv` | 0.201 ms/万 px²（fits.C） |
| FeatureMatch（SIFT，默认） | `feature` / `featurematch` / `fm` / `sift` / `feature-sift` | 6 个 ROI 中位 1597 ms（1517–1710） |
| FeatureMatch（ORB） | `feature-orb` / `fm-orb` / `orb` | 6 个 ROI 中位 231 ms（180–266） |
| FeatureMatch（BRISK） | `feature-brisk` / `fm-brisk` / `brisk` | 6 个 ROI 中位 579 ms（433–1241） |
| FeatureMatch（KAZE） | `feature-kaze` / `fm-kaze` / `kaze` | 6 个 ROI 中位 3412.5 ms（2700–3988） |
| FeatureMatch（AKAZE） | `feature-akaze` / `fm-akaze` / `akaze` | 6 个 ROI 中位 683 ms（489–841） |
| NeuralNetworkClassify | `nn-classify` / `classify` / `nnc` | 8 个 ROI 中位 0.5 ms（范围 0–5 ms） |
| NeuralNetworkDetect | `nn-detect` / `detect` / `nnd` | 8 个 ROI 中位 16 ms（范围 13–17 ms） |
| NN 两类一起看 | `nn` | 上面两行都输出 |

ROI 面积写 `宽x高` 或 `宽*高`（也认 `宽×高`），例如 `1280x720`、`1280*720`、`1280×720`；
宽高必须为正整数。也可以直接传图片文件或图片文件夹：图片按实际像素宽高作为 ROI；
文件夹递归扫描 `.png` / `.jpg` / `.jpeg` / `.webp` / `.bmp`，逐张输出估算。
相对路径按当前工作目录解析，找不到时再按仓库根目录；绝对路径直接使用。两种路径都支持图片和文件夹。
此外也会按 `assets/resource/image`（MaaFW pipeline 的 `template` 根目录）解析，所以可直接写 pipeline 里的 `Base/HelpButton.png` 或文件夹 `Base`；`images/Base/...` / `image/Base/...` 前缀也会去掉后按该根目录找。
OCR det+rec 默认按 1 行文字，`--lines N` / `--words N` / `--texts N` 每多 1 行或候选词加 20 ms。
`--json` 输出机器可读结果：顶层 `command` / `recognition` / `results`，每个结果含
`kind` / `label` / `roi`（`width` / `height` / `area_px` / `source`）/ `ms` / `note` / `detail` / `model`；
多张图片、文件夹或 `nn` 的两类结果都会平铺在 `results` 数组里。JSON 用 ASCII 转义，
Windows 下重定向到文件不会因控制台编码被替换成乱码。

### 多个模板 / 多行文字

- `--templates N`（仅 `tm` / `tm-green`）：同一节点的 `template` 列表有 N 张图。每多 1 张按 512×512 ROI 实测 38.1 ms/张、按 ROI 面积同比例加；`tm-green` 的多模板按同比例近似（未单独测）。
- `--lines N` / `--words N` / `--texts N`（仅 `ocr`）：识别出 N 行文字或 N 个候选词；det 底价固定，每多 1 行/词加约 20 ms。

`146x44` 这类小 ROI 的线性拟合值可能为负，按 0 计并显示为 `<1 ms`；输出会标注“1 ms 计时分辨率”，表示实际耗时低于日志的 1 ms 计数精度。

一次输出示例：

```text
$ python tools/recognition-cost/cli.py cost tm 1280x720
识别：TemplateMatch（tm）
ROI：1280×720 = 921,600 px^2（92.16 万 px^2）
估算：108.8 ms
模型：tm_roi.json 的 14 个 ROI 点线性拟合：1.20 ms/万 px^2，截距 -1.7 ms，R^2=0.992

注：单次识别 cost，不含派发/截图；绝对 ms 受机器状态影响，只用于比较与拐点判断。
```

估算值来自快照拟合，不是实时测量；同机跨轮次绝对值会变（见 `docs/methodology.md` 的「已知偏差」）。

## 输入

`data/` 下的六份 JSON 是离线基准快照（MaaFW v5.15.0、CPU、`CustomController` + 内存帧；`feature_roi.json` 为 2026-12-24 重测，其余为 2026-12-17）；同目录的 `TavernButton1.png` 是 FeatureMatch 基准模板，只用于复现实验，不参与工具运行：

| 文件 | 内容 | 来源实验 |
| --- | --- | --- |
| `tm_roi.json` | TemplateMatch 的 ROI 面积扫描、green_mask、模板尺寸 | `tm_roi` |
| `ocr_roi.json` | OCR det+rec / only_rec 的面积、宽度、高度、行数、aspect | `ocr_roi` |
| `counts_roi.json` | Template 候选图片数、OCR 候选词数 | `counts_roi` |
| `color_roi.json` | ColorMatch RGB/连域/HSV 的面积扫描 + TM 同 run 对照 | `color_roi` |
| `feature_roi.json` | FeatureMatch 五检测器（SIFT/ORB/BRISK/KAZE/AKAZE）的 ROI 面积扫描（`data/TavernButton1.png` 165×153 模板，ratio 0.75） | `feature_roi` |
| `nn_roi.json` | NeuralNetworkClassify/Detect 的 ROI 面积扫描（最小 ONNX 模型） | `nn_roi` |

测量方法、样本量、公式与已知偏差见 [`docs/methodology.md`](docs/methodology.md)。数据是快照：**改图不改数据；要换数据得重跑对应实验**（实验脚本目前是一次性脚本，不在本工具内）。

## 输出

默认写到 `temp/recognition-cost/charts/`（`temp/` 在 `.gitignore`），共 20 张：

- `lines`：`tm-area` / `tm-green-mask` / `ocr-detrec-{full,small,large,detinput}` / `onlyrec-{area,aspect}`（8 张）
- `compare`：`compare-{tm,ocr,onlyrec,recognizers}`（4 张）
- `counts`：`counts-{tm-templates,ocr-words}` + `compare-counts`（3 张）
- `color`：`compare-color` + `color-roi`（2 张）
- `feature`：`feature-roi` / `feature-detectors`（2 张）
- `nn`：`nn-roi`（1 张）

图轴约定：面积轴封顶 1280×720 = 92.16 万 px²；OCR 的 det 输入轴封顶 960×544 = 52.2 万 px²。

## 目录

```text
tools/recognition-cost/
├── cli.py                # 统一入口（charts / cost / selftest）
├── lib/
│   ├── plot_lines.py     # 单图：TM / OCR / only_rec
│   ├── plot_compare.py   # TM / OCR / only_rec 合并对照
│   ├── plot_counts.py    # 候选数量图
│   ├── plot_color.py     # ColorMatch 图
│   ├── plot_feature.py   # FeatureMatch 五检测器图
│   ├── plot_nn.py        # NN 图
│   ├── chart_args.py     # charts 的 --only / --data-dir 纯逻辑校验（不依赖 matplotlib）
│   ├── cost.py           # `cost` 子命令：识别类型别名、ROI（尺寸/图片/文件夹）解析、成本拟合
│   ├── roi_metrics.py    # 纯逻辑 ROI 度量：wh / det_size / det_input / median_by_x / 面积上限
│   └── selftest.py       # 纯逻辑自检（只 import cost / roi_metrics / chart_args）
├── data/                 # 六份 JSON 快照 + FeatureMatch 基准模板 TavernButton1.png
├── models/               # NN 基准用的最小 ONNX（tiny_cls / tiny_det）
└── docs/methodology.md   # 口径与偏差
```

改法约定见 [`AGENTS.md`](AGENTS.md)。
