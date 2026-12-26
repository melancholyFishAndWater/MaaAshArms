"""按识别类型与 ROI 宽×高估算单次识别成本。

数据来自同目录 `data/*.json` 的离线快照（MaaFW v5.15.0、CPU）：
- TemplateMatch：`tm_roi.json` 的 ROI 面积线性拟合
- TemplateMatch + green_mask：`tm_roi.json` 的 green_mask=true 四点拟合
- OCR det+rec：`ocr_roi.json` 的 det 输入面积拟合 + 每多一行 20 ms
- OCR only_rec：aspect ≤319/48 取平台中位，否则按输入宽（48×aspect）拟合
- ColorMatch：`color_roi.json` 的 `fits`（A/B/C）
- FeatureMatch（SIFT/ORB/BRISK/KAZE/AKAZE）/ NN：取各 ROI 的中位（ROI 只做 mask）

    python tools/recognition-cost/cli.py cost tm 1280x720
    python tools/recognition-cost/cli.py cost tm path/to/screenshot.png
    python tools/recognition-cost/cli.py cost tm path/to/screenshots/
"""

from __future__ import annotations

import json
import os
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

from .roi_metrics import det_input, det_size

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("RECOGNITION_COST_DATA", str(HERE.parent / "data")))
REPO_ROOT = HERE.parents[2]
IMAGE_ROOT = REPO_ROOT / "assets" / "resource" / "image"

ONLYREC_ASPECT_LIMIT = 319 / 48
OCR_LINE_MS = 20.0
TM_TEMPLATE_REF_AREA_WAN = 512 * 512 / 1e4

TYPE_LABELS: dict[str, str] = {
    "tm": "TemplateMatch",
    "tm-green": "TemplateMatch + green_mask",
    "ocr": "OCR det+rec",
    "onlyrec": "OCR only_rec",
    "color": "ColorMatch（RGB，connected=false）",
    "color-connected": "ColorMatch（RGB，connected=true）",
    "color-hsv": "ColorMatch（HSV，connected=false）",
    "feature": "FeatureMatch（SIFT）",
    "feature-orb": "FeatureMatch（ORB）",
    "feature-brisk": "FeatureMatch（BRISK）",
    "feature-kaze": "FeatureMatch（KAZE）",
    "feature-akaze": "FeatureMatch（AKAZE）",
    "nn-classify": "NeuralNetworkClassify",
    "nn-detect": "NeuralNetworkDetect",
    "nn": "NeuralNetwork classify/detect",
}

TYPE_ALIASES: dict[str, str] = {}
for _canonical, _aliases in {
    "tm": ("tm", "template", "template-match", "templatematch", "tpl", "tmpl", "templ"),
    "tm-green": ("tm-green", "tm_green", "tmg", "green", "green-mask"),
    "ocr": ("ocr", "detrec", "det-rec", "det+rec", "ocr-detrec", "ocr-det+rec"),
    "onlyrec": ("onlyrec", "only-rec", "only_rec", "ocr-onlyrec", "ocr-only-rec", "only"),
    "color": ("color", "colour", "colormatch", "color-match", "rgb", "cm"),
    "color-connected": ("color-connected", "color-conn", "connected", "color-b",
                        "cm-connected", "cm-conn"),
    "color-hsv": ("color-hsv", "hsv", "color-c", "cm-hsv"),
    "feature": ("feature", "featurematch", "feature-match", "fm", "sift",
                "feature-sift", "fm-sift"),
    "feature-orb": ("feature-orb", "feature_orb", "fm-orb", "orb",
                    "featurematch-orb"),
    "feature-brisk": ("feature-brisk", "feature_brisk", "fm-brisk", "brisk",
                      "featurematch-brisk"),
    "feature-kaze": ("feature-kaze", "feature_kaze", "fm-kaze", "kaze",
                     "featurematch-kaze"),
    "feature-akaze": ("feature-akaze", "feature_akaze", "fm-akaze", "akaze",
                      "featurematch-akaze"),
    "nn-classify": ("nn-classify", "nn_classify", "nnclassify", "classify", "nnc",
                    "nn-class", "neuralnetworkclassify", "neural-network-classify"),
    "nn-detect": ("nn-detect", "nn_detect", "nndetect", "detect", "nnd", "nn-det",
                  "neuralnetworkdetect", "neural-network-detect"),
    "nn": ("nn", "neuralnetwork", "neural-network"),
}.items():
    for _alias in _aliases:
        TYPE_ALIASES[_alias] = _canonical

ROI_PATTERN = re.compile(r"^\s*(\d+)\s*[xX×*]\s*(\d+)\s*$")
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})


def _normalize_type(text: str) -> str:
    return re.sub(r"\s+", "-", text.strip().lower().replace("_", "-"))


def resolve_type(text: str) -> str:
    """把识别类型或简写解析成规范键；未知时抛 ValueError。"""
    try:
        return TYPE_ALIASES[_normalize_type(text)]
    except KeyError:
        known = "、".join(TYPE_LABELS)
        raise ValueError(f"未知识别类型：{text}（可用：{known}；支持常见简写）") from None


def validate_options(kind: str, lines: int | None, templates: int | None) -> None:
    """校验只对特定识别类型有效的选项；CLI 与 selftest 共用同一份判据。"""
    if lines is not None and kind != "ocr":
        raise ValueError("--lines / --words / --texts 只用于 OCR det+rec（ocr）")
    if templates is not None and kind not in {"tm", "tm-green"}:
        raise ValueError("--templates 只用于 TemplateMatch（tm / tm-green）")


def parse_roi(text: str) -> tuple[int, int]:
    """解析 ROI 宽×高：支持 `1280x720` / `1280*720` / `1280×720`。"""
    match = ROI_PATTERN.match(text)
    if match is None:
        raise ValueError("ROI 面积要写成 宽x高 或 宽*高，例如 1280x720 / 1280*720")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        raise ValueError("ROI 宽高必须为正整数")
    return width, height


@dataclass(frozen=True)
class RoiInput:
    width: int
    height: int
    label: str = ""


def read_image_size(path: Path) -> tuple[int, int]:
    """用 Pillow 读图片的像素宽高（不看 EXIF 方向，按实际帧大小）。"""
    from PIL import Image

    try:
        with Image.open(path) as image:
            width, height = image.size
    except OSError as exc:
        raise ValueError(f"读不出图片尺寸：{path}（{exc}）") from None
    if width <= 0 or height <= 0:
        raise ValueError(f"图片尺寸无效：{path}")
    return int(width), int(height)


def _path_candidates(text: str) -> list[Path]:
    path = Path(text).expanduser()
    if path.is_absolute():
        return [path]
    candidates = [path, REPO_ROOT / path, IMAGE_ROOT / path]
    parts = path.parts
    if parts and parts[0].lower() in {"image", "images"}:
        candidates.append(IMAGE_ROOT.joinpath(*parts[1:]))
    unique: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        # 当前工作目录就是仓库根时，`Path(text)` 与 `REPO_ROOT / text` 指向同一处；
        # 按解析后的路径去重，避免同一候选被查找/报错两次。
        identity = candidate.resolve()
        if identity not in seen:
            seen.add(identity)
            unique.append(candidate)
    return unique


def resolve_roi(text: str) -> list[RoiInput]:
    """把 ROI 参数解析成一组宽高：尺寸、图片文件或图片文件夹（递归）。

    相对路径先按当前工作目录、仓库根目录、`assets/resource/image` 依次找；
    `images/` / `image/` 前缀会去掉后按图片根目录找；绝对路径直接使用。
    """
    if not text.strip():
        raise ValueError("ROI 不能为空：请传 宽x高（例如 1280x720）或图片/图片文件夹路径")
    if ROI_PATTERN.match(text):
        width, height = parse_roi(text)
        return [RoiInput(width, height)]
    paths = _path_candidates(text)
    for path in paths:
        if path.is_file():
            width, height = read_image_size(path)
            return [RoiInput(width, height, label=Path(text).expanduser().as_posix())]
    for path in paths:
        if not path.is_dir():
            continue
        images = sorted(
            p for p in path.rglob("*")
            if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
        )
        if not images:
            suffixes = "/".join(sorted(IMAGE_SUFFIXES))
            raise ValueError(f"文件夹里没有图片：{path}（支持 {suffixes}）")
        return [
            RoiInput(*read_image_size(p), label=p.relative_to(path).as_posix())
            for p in images
        ]
    raise ValueError(
        f"ROI 面积要写成 宽x高 或 宽*高（例如 1280x720 / 1280*720），"
        f"或传存在的图片/图片文件夹（相对路径按当前工作目录或仓库根目录）：{text}"
    )


@dataclass(frozen=True)
class Fit:
    slope: float
    intercept: float
    r2: float
    n: int


def linear_fit(points: list[tuple[float, float]]) -> Fit:
    if len(points) < 2:
        raise ValueError("线性拟合至少需要 2 个点")
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    slope = (sum((x - mean_x) * (y - mean_y) for x, y in points) / denominator
             if denominator else 0.0)
    intercept = mean_y - slope * mean_x
    predicted = [slope * x + intercept for x in xs]
    ss_res = sum((y - y_hat) ** 2 for y, y_hat in zip(ys, predicted))
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    r2 = 1 - ss_res / ss_tot if ss_tot else 1.0
    return Fit(slope, intercept, r2, len(points))


_CACHE: dict[str, dict] = {}


def _load(name: str) -> dict:
    if name not in _CACHE:
        path = DATA / name
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"读不出数据快照 {path}：{exc}") from None
        try:
            _CACHE[name] = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"数据快照不是合法 JSON：{path}（{exc}）") from None
    return _CACHE[name]


def _tm_fit(green: bool) -> Fit:
    tm = _load("tm_roi.json")
    points = []
    for case in tm["green" if green else "roi"].values():
        spec = case["spec"]
        if green and not spec.get("green_mask"):
            continue
        points.append((float(spec["area"]) / 1e4, float(case["cost"]["median"])))
    return linear_fit(points)


def _tm_template_rate() -> float:
    """512×512 ROI 下每多一张模板的实测斜率（ms/张）。"""
    counts = _load("counts_roi.json")
    points = [
        (float(case["spec"]["template_count"]), float(case["cost_median"]))
        for case in counts["A"].values()
    ]
    return linear_fit(points).slope


def _ocr_det_fit() -> Fit:
    ocr = _load("ocr_roi.json")
    points = []
    seen: set[tuple[int, int]] = set()
    for group in ("scan_detrec", "sat"):
        for case in ocr[group].values():
            roi = case["spec"]["roi"]
            width, height = int(roi[2]), int(roi[3])
            if (width, height) in seen:
                continue
            seen.add((width, height))
            points.append((det_input(width, height) / 1e4, float(case["cost"]["median"])))
    return linear_fit(points)


def _onlyrec_model() -> tuple[float, Fit]:
    ocr = _load("ocr_roi.json")
    plateau = []
    for case in ocr["aspect"].values():
        roi = case["spec"]["roi"]
        if int(roi[2]) / int(roi[3]) <= ONLYREC_ASPECT_LIMIT:
            plateau.append(float(case["cost"]["median"]))
    points = []
    for group in ("aspect", "width"):
        for case in ocr[group].values():
            roi = case["spec"]["roi"]
            aspect = int(roi[2]) / int(roi[3])
            if aspect > ONLYREC_ASPECT_LIMIT:
                points.append((48.0 * aspect, float(case["cost"]["median"])))
    return statistics.median(plateau), linear_fit(points)


def _color_fit(group: str) -> Fit:
    color = _load("color_roi.json")
    linear = color["fits"][group]["linear"]
    return Fit(
        float(color["fits"][group]["slope_ms_per_10kpx"]),
        float(linear["a"]),
        float(linear["r2"]),
        len(color[group]),
    )


@dataclass(frozen=True)
class Estimate:
    key: str
    label: str
    roi_w: int
    roi_h: int
    ms: float
    model: str
    detail: str = ""
    note: str = ""


def estimate_to_dict(result: Estimate, source: str = "") -> dict:
    """把一个 Estimate 转成 `--json` 输出里的结果对象。"""
    return {
        "kind": result.key,
        "label": result.label,
        "roi": {
            "width": result.roi_w,
            "height": result.roi_h,
            "area_px": result.roi_w * result.roi_h,
            "source": source,
        },
        "ms": round(result.ms, 3),
        "note": result.note,
        "detail": result.detail,
        "model": result.model,
    }


def _clamp(ms: float) -> float:
    return max(0.0, ms)


def _tm_estimate(kind: str, width: int, height: int, templates: int = 1) -> Estimate:
    fit = _tm_fit(kind == "tm-green")
    area_wan = width * height / 1e4
    raw = fit.slope * area_wan + fit.intercept
    ms = _clamp(raw)
    detail = ""
    if templates > 1:
        rate = _tm_template_rate() * area_wan / TM_TEMPLATE_REF_AREA_WAN
        extra = max(0.0, rate) * (templates - 1)
        ms += extra
        detail = (f"模板数：{templates}（每多 1 张按 512×512 实测 "
                  f"{rate:.1f} ms、按面积同比例：+{extra:.1f} ms）")
    point = f"green_mask=true 的 {fit.n} 个点" if kind == "tm-green" else f"{fit.n} 个 ROI 点"
    model = (f"tm_roi.json 的 {point}线性拟合：{fit.slope:.2f} ms/万 px^2，"
             f"截距 {fit.intercept:+.1f} ms，R^2={fit.r2:.3f}")
    note = ""
    if raw < 0:
        note = "线性拟合为负，按 0 计；1 ms 计时分辨率"
    elif ms < 1:
        note = "低于 1 ms 计时分辨率"
    return Estimate(kind, TYPE_LABELS[kind], width, height, ms, model,
                    detail=detail, note=note)


def _ocr_estimate(width: int, height: int, lines: int) -> Estimate:
    fit = _ocr_det_fit()
    det_w, det_h = det_size(width, height)
    det_px = det_w * det_h
    ms = _clamp(fit.slope * det_px / 1e4 + fit.intercept + OCR_LINE_MS * (lines - 1))
    detail = (f"det 输入：{det_w}×{det_h} = {det_px:,} px^2（{det_px / 1e4:.2f} 万 px^2）\n"
              f"文字/候选词：{lines}（额外 {OCR_LINE_MS * (lines - 1):.0f} ms）")
    model = (f"ocr_roi.json 的 {fit.n} 个 det 点线性拟合：{fit.slope:.2f} ms/万 det px^2，"
             f"截距 {fit.intercept:.1f} ms，R^2={fit.r2:.4f}；每多 1 行/词 +{OCR_LINE_MS:.0f} ms")
    return Estimate("ocr", TYPE_LABELS["ocr"], width, height, ms, model,
                    detail=detail, note=f"{lines} 行文字/候选词")


def _onlyrec_estimate(width: int, height: int) -> Estimate:
    plateau, fit = _onlyrec_model()
    aspect = width / height
    detail = f"宽高比：{aspect:.2f}（拐点 {ONLYREC_ASPECT_LIMIT:.2f}）"
    if aspect <= ONLYREC_ASPECT_LIMIT:
        model = f"ocr_roi.json 的 aspect 平台中位：{plateau:.1f} ms（18–19 ms，ROI 面积无关）"
        return Estimate("onlyrec", TYPE_LABELS["onlyrec"], width, height, plateau, model,
                        detail=detail)
    input_width = 48.0 * aspect
    ms = _clamp(fit.slope * input_width + fit.intercept)
    model = (f"ocr_roi.json 的 aspect/width 组 {fit.n} 个点线性拟合："
             f"{fit.slope:.3f} ms/输入宽 px（输入宽=48×aspect），"
             f"截距 {fit.intercept:+.1f} ms，R^2={fit.r2:.3f}")
    return Estimate("onlyrec", TYPE_LABELS["onlyrec"], width, height, ms, model,
                    detail=detail)


def _color_estimate(kind: str, width: int, height: int) -> Estimate:
    group = {"color": "A", "color-connected": "B", "color-hsv": "C"}[kind]
    fit = _color_fit(group)
    raw = fit.slope * width * height / 1e4 + fit.intercept
    ms = _clamp(raw)
    model = (f"color_roi.json fits.{group}：{fit.slope:.3f} ms/万 px^2，"
             f"截距 {fit.intercept:+.2f} ms，R^2={fit.r2:.3f}")
    note = "拟合值为负，按 0 计；1 ms 计时分辨率" if raw < 0 else ""
    return Estimate(kind, TYPE_LABELS[kind], width, height, ms, model, note=note)


FEATURE_DETECTORS: dict[str, str] = {
    "feature": "SIFT",
    "feature-orb": "ORB",
    "feature-brisk": "BRISK",
    "feature-kaze": "KAZE",
    "feature-akaze": "AKAZE",
}


def _feature_estimate(kind: str, width: int, height: int) -> Estimate:
    detector = FEATURE_DETECTORS[kind]
    data = _load("feature_roi.json")
    values: list[float] = []
    for case in data["cases"].values():
        spec = case.get("spec", {})
        case_detector = str(spec.get("detector", "SIFT")).upper()
        if case_detector in {"(DEFAULT)", "DEFAULT", ""}:
            case_detector = "SIFT"
        if case_detector == detector:
            values.append(float(case["cost_median"]))
    if not values:
        available = sorted({
            str(case.get("spec", {}).get("detector", "SIFT")).upper()
            for case in data["cases"].values()
        })
        raise ValueError(
            f"feature_roi.json 没有 {detector} 的测量数据（可用：{', '.join(available)}）")
    median = statistics.median(values)
    model = (f"feature_roi.json 的 {detector} {len(values)} 个 ROI 中位"
             f"（{min(values):.0f}–{max(values):.0f} ms）；"
             "检测在整帧做，ROI 只做 mask")
    return Estimate(kind, TYPE_LABELS[kind], width, height, median, model)


def _nn_estimate(group: str, width: int, height: int) -> Estimate:
    values = [
        float(case["cost_median"])
        for case in _load("nn_roi.json")["cases"].values()
        if case["spec"]["group"] == group
    ]
    median = statistics.median(values)
    input_size = "64×64" if group == "classify" else "640×640"
    key = f"nn-{group}"
    model = (f"nn_roi.json 的 {len(values)} 个 ROI 中位（范围 {min(values):.0f}–{max(values):.0f} ms）；"
             f"模型输入固定 {input_size}，ROI 只 resize/pad")
    return Estimate(key, TYPE_LABELS[key], width, height, median, model)


def estimate(kind: str, width: int, height: int, lines: int = 1,
             templates: int = 1) -> list[Estimate]:
    """按规范类型键估算；`nn` 同时返回 classify 与 detect 两行。"""
    if kind == "tm" or kind == "tm-green":
        return [_tm_estimate(kind, width, height, templates)]
    if kind == "ocr":
        return [_ocr_estimate(width, height, lines)]
    if kind == "onlyrec":
        return [_onlyrec_estimate(width, height)]
    if kind in {"color", "color-connected", "color-hsv"}:
        return [_color_estimate(kind, width, height)]
    if kind in FEATURE_DETECTORS:
        return [_feature_estimate(kind, width, height)]
    if kind == "nn":
        return [_nn_estimate("classify", width, height), _nn_estimate("detect", width, height)]
    if kind in {"nn-classify", "nn-detect"}:
        return [_nn_estimate(kind.removeprefix("nn-"), width, height)]
    raise ValueError(f"未知识别类型键：{kind}")


def format_estimate(result: Estimate, source: str = "") -> str:
    area = result.roi_w * result.roi_h
    size_text = f"{result.roi_w}×{result.roi_h} = {area:,} px^2（{area / 1e4:.2f} 万 px^2）"
    roi_text = f"{source} {size_text}" if source else size_text
    lines = [
        f"识别：{result.label}（{result.key}）",
        f"ROI：{roi_text}",
    ]
    if result.detail:
        lines.append(result.detail)
    suffix = f"（{result.note}）" if result.note else ""
    estimate_text = "<1 ms" if "1 ms 计时分辨率" in result.note else f"{result.ms:.1f} ms"
    lines.append(f"估算：{estimate_text}{suffix}")
    lines.append(f"模型：{result.model}")
    return "\n".join(lines)
