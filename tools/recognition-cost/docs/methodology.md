# 识别成本图表的测量口径

本工具只负责渲染；数据来自 2026-12-17 的离线基准（MaaFW **v5.15.0**，`deps/bin`，Python 3.14，CPU 推理，DirectML 无可用 GPU 时回落 CPU）。所有实验都用 `CustomController` 返回内存帧、`Resource` 注入模板/模型、`Tasker.post_task → job.wait()`，单次识别的 `[cost=..ms]` 取自 `maafw.log`（不含派发/截图/动作）。`feature_roi.json` 于 2026-12-24 重测并覆盖旧快照：模板 `data/TavernButton1.png`（165×153）、ratio 0.75、帧 `debug/on_error/2026.12.18-23.49.44.186_FactoryClickCharacter.png`、6 个 ROI × 5 个 detector、n=5、1 轮预热 + 5 s 满载；旧 62×63 LevelArrowGreen 模板在 ratio 0.6 下 ORB/AKAZE 的 good_matches=0，所以换大模板并放宽容差后 5 个 detector 全部 n_ok=5/5。

## 数据文件与实验

| JSON | 实验 | 样本 |
| --- | --- | --- |
| `tm_roi.json` | TemplateMatch：ROI 64²→1280×720；40 px 模板；另测 green_mask、模板尺寸 | n=15，轮转，1 轮预热 + 20 s 满载 |
| `ocr_roi.json` | OCR det+rec / only_rec：紧贴文字→整帧、只改宽/高、行数 1 vs 3、960 饱和、aspect 扫描、真机截图 | n=15，同上 |
| `counts_roi.json` | Template 候选图片数 1–16；OCR 候选词数 1–6（4 字/词、36 px） | n=15，同上 |
| `color_roi.json` | ColorMatch：RGB/connected/HSV 三组 ROI 扫描 + 同 run 的 TemplateMatch 4 点 | n=15，同上 |
| `feature_roi.json` | FeatureMatch 五检测器（SIFT/ORB/BRISK/KAZE/AKAZE）：6 个 ROI；`data/TavernButton1.png` 模板、ratio 0.75 | n=5，1 轮预热 + 5 s 满载（2026-12-24 重测） |
| `nn_roi.json` | NeuralNetworkClassify/Detect：8 个 ROI；最小 ONNX 模型 | n=11，1 轮预热 + 10 s 满载 |

## 主要结论（图里对应的量）

- **TemplateMatch**：线性于 ROI 像素面积（本工具数据：约 1.2–1.3 ms/万 px²；整帧约 107 ms），无饱和；同面积形状无差别；`green_mask` ×3.5–4.6。
- **OCR det+rec**：`cost = 15 ms + 2.1×10⁻³ ms × det 输入 px + ≈20 ms × 检出文本行数`；det 输入把 ROI 缩到最大边 ≤960（16:9 全屏恒 960×544），超过后饱和。
- **OCR only_rec**：输入恒 `3×48×max(319, 48·aspect)`；aspect ≤6.65 时 18–19 ms 恒定，之后按 0.068 ms/输入宽 px 涨。
- **ColorMatch**：线性于 ROI 面积，0.13 ms/万 px²（RGB 不连域；整帧 12 ms）；connected=true ×1.77、HSV ×1.54；比同 run 的 TemplateMatch 便宜约 24×。
- **FeatureMatch**：检测在整帧上做、ROI 只做 mask（`FeatureMatcher.cpp:60`），不能按 ROI 面积线性缩放（SIFT 1517–1710）；跨 6 个 ROI 中位 SIFT 1597、ORB 231、BRISK 579、KAZE 3412.5、AKAZE 683 ms（同模板同 run，只比相对量级）。
- **NN classify/detect**：模型输入固定（64×64 / 640×640），ROI 只 resize/pad；classify 0–5 ms、detect 13–17 ms（最小模型下限，真实模型成本另计）。
- **候选数**：Template 每多一张 40×40 模板 ≈38 ms；OCR 每多一个候选词 ≈19.4–20.1 ms rec，det 底价固定。

## CLI 估算（`cost` 子命令）

`python tools/recognition-cost/cli.py cost <识别类型> <宽x高>` 直接读同一批 JSON 快照算单次 cost：

- **TemplateMatch / green_mask**：对 `tm_roi.json` 的 ROI 点做最小二乘线性拟合，按 ROI 面积（万 px²）代入；green_mask 用 `green_mask=true` 的 4 个点单独拟合。`--templates N` 按 `counts_roi.json` 的模板数斜率 38.1 ms/张（512×512 基准）乘以面积比例加到单模板成本上。
- **OCR det+rec**：先算 det 输入（最大边 ≤960、按 32 对齐），对 `ocr_roi.json` 的 `scan_detrec + sat` 去重后做线性拟合（21.01 ms/万 det px²、截距 15.3 ms、R²=0.9995）；默认 1 行，`--lines N` / `--words N` / `--texts N` 按每多 1 行/候选词 +20 ms（`content-1line` vs `content-3line` 实测 +41 ms；词数实验 19.4–20.1 ms/词）。
- **OCR only_rec**：aspect ≤319/48 取 `aspect` 组平台中位 18.5 ms；超过时按 `aspect + width` 组拟合的 0.065 ms/输入宽 px（输入宽=48×aspect）计算。
- **ColorMatch**：直接取 `color_roi.json` 的 `fits.A/B/C`（截距 + 斜率×面积）。
- **FeatureMatch**：`feature` 默认 SIFT，`feature-orb` / `feature-brisk` / `feature-kaze` / `feature-akaze` 分别取 `feature_roi.json` 对应 detector 的 6 个 ROI 中位；ROI 只做 mask，不是可用的面积杠杆，代入任意宽高只影响输出里的面积行。
- **NN**：取对应组所有 ROI 的中位；ROI 面积不影响成本，代入任意宽高只影响输出里的面积行。

ROI 参数除 `宽x高` / `宽*高` 外也可传图片文件或图片文件夹：图片按 Pillow 读到的实际像素宽高作为 ROI；文件夹递归扫描 `.png` / `.jpg` / `.jpeg` / `.webp` / `.bmp`，逐张输出估算。相对路径按当前工作目录、仓库根目录、`assets/resource/image`（MaaFW pipeline 的 `template` 根目录）依次解析；`images/` / `image/` 前缀会去掉后按图片根目录查找；绝对路径直接使用。估算值保留 1 位小数，低于 1 ms 时显示 `<1 ms`；拟合截距为负导致成本为负时按 0 计并标注「1 ms 计时分辨率」。`cost` 不读设备、不重新测量，绝对 ms 的偏差见下节。

## 图轴约定

- 面积轴统一封顶 **1280×720 = 92.16 万 px²**（画面默认值，也是 ROI 上限）；`det 输入轴` 封顶 **960×544 = 52.2 万 px²**。
- `compare-recognizers.png` 用 log-log（量级 1–1100 ms）；其余面积图用线性坐标。

## 已知偏差与边界

- **机器状态**：同一代码跨轮次 TemplateMatch 512² 26/36/69 ms（2.5×），OCR 整帧 ≤5%；图表只用于同 run 的比例与拐点，绝对 ms 报区间。
- **版本**：仓库钉 v5.15.0；`import maa` 默认可能加载 wheel 自带 v5.12.2，实验通过 `MAAFW_BINARY_PATH=<repo>/deps/bin` 固定。两版在这些路径上无系统差异（OCR ≤5%）。
- **FeatureMatch**：2026-12-24 重测的 5 个 detector 都 n_ok=5/5；绝对值随模板大小/keypoint 数与机器状态变化（SIFT 中位 1597 ms，旧快照 724 ms），只信同 run 内各 detector 的相对比较。换模板或 ratio 后需重测。
- **NN**：classify/detect 的模型是本地生成的最小 ONNX（detect 输出为常量），绝对 ms 只代表 ORT 调用 + resize/pad 的下限，不代表真实 YOLO 的推理成本。
- **OCR 内容**：合成帧 1–3 行文字；真机整帧 35 行做过行数项核对。
- **并行**：单节点串行测量；并行派发时绝对值会抬升，比例预期不变。
