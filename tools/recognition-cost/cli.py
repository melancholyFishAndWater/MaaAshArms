#!/usr/bin/env python
"""tools/recognition-cost 的统一入口：渲染识别成本图表、估算单次识别成本。

    python tools/recognition-cost/cli.py charts
    python tools/recognition-cost/cli.py charts --only lines,counts
    python tools/recognition-cost/cli.py cost tm 1280x720
    python tools/recognition-cost/cli.py cost ocr 1280*720 --lines 1
    python tools/recognition-cost/cli.py cost tm 512x512 --templates 8
    python tools/recognition-cost/cli.py cost ocr 1280x720 --words 4
    python tools/recognition-cost/cli.py cost tm path/to/screenshot.png
    python tools/recognition-cost/cli.py cost tm path/to/screenshots/
    python tools/recognition-cost/cli.py selftest

`charts` 从 `--data-dir`（默认本目录 `data/`）读六份 JSON 快照，把 20 张 PNG 写到
`--out-dir`（默认 `temp/recognition-cost/charts/`）。`cost` 用同一份快照按识别类型和
ROI 宽×高估算单次识别成本（识别类型支持简写，ROI 支持 `1280x720` / `1280*720`、
图片文件或图片文件夹；FeatureMatch 支持 SIFT/ORB/BRISK/KAZE/AKAZE）。
`selftest` 只跑纯逻辑断言，不写文件。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parents[1]
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

# 名字 → 实现模块（模块在 lib/ 下，按需 import；import 前必须先设好两个环境变量）
MODULES = {
    "lines": "lib.plot_lines",
    "compare": "lib.plot_compare",
    "counts": "lib.plot_counts",
    "color": "lib.plot_color",
    "feature": "lib.plot_feature",
    "nn": "lib.plot_nn",
}

from lib.chart_args import check_data_dir, parse_only


def _load(name: str):
    import importlib

    return importlib.import_module(MODULES[name])


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"不是整数：{text}") from None
    if value < 1:
        raise argparse.ArgumentTypeError("必须 ≥ 1")
    return value


def render(data_dir: Path, out_dir: Path, only: Sequence[str]) -> int:
    os.environ["RECOGNITION_COST_DATA"] = str(data_dir)
    os.environ["RECOGNITION_COST_CHARTS"] = str(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in only:
        _load(name).main()
    return 0


def estimate_cost(recognition: str, roi: str, lines: int | None, templates: int | None,
                  data_dir: Path, as_json: bool = False) -> int:
    data_dir = data_dir.resolve()
    if not data_dir.is_dir():
        raise ValueError(f"数据目录不存在或不是目录：{data_dir}")
    os.environ["RECOGNITION_COST_DATA"] = str(data_dir)
    from lib.cost import (estimate, estimate_to_dict, format_estimate, resolve_roi,
                          resolve_type, validate_options)

    kind = resolve_type(recognition)
    validate_options(kind, lines, templates)
    roi_inputs = resolve_roi(roi)
    if as_json:
        results = []
        for roi_input in roi_inputs:
            for result in estimate(kind, roi_input.width, roi_input.height,
                                   lines or 1, templates or 1):
                results.append(estimate_to_dict(result, source=roi_input.label))
        # 用 ASCII 转义：Windows 下重定向时控制台编码可能是 GBK，非 ASCII 字符会被替换。
        print(json.dumps({"command": "cost", "recognition": kind, "results": results},
                         ensure_ascii=True, indent=2))
        return 0
    for roi_index, roi_input in enumerate(roi_inputs):
        if roi_index:
            print()
        results = estimate(kind, roi_input.width, roi_input.height, lines or 1, templates or 1)
        for result_index, result in enumerate(results):
            if result_index:
                print()
            print(format_estimate(result, source=roi_input.label))
    print()
    print("注：单次识别 cost，不含派发/截图；绝对 ms 受机器状态影响，只用于比较与拐点判断。")
    return 0


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog or "python tools/recognition-cost/cli.py",
        description="识别成本：把 JSON 快照渲染成 PNG，或按识别类型和 ROI 估算单次成本。",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    charts = sub.add_parser("charts", help="渲染全部图表", description="渲染全部图表")
    charts.add_argument("--data-dir", type=Path, default=TOOL_DIR / "data",
                        help="JSON 快照目录（默认 tools/recognition-cost/data）")
    charts.add_argument("--out-dir", type=Path,
                        default=REPO_ROOT / "temp" / "recognition-cost" / "charts",
                        help="PNG 输出目录（默认 temp/recognition-cost/charts）")
    charts.add_argument("--only", default=",".join(MODULES),
                        help=f"只渲染哪些组，逗号分隔（{','.join(MODULES)}）")

    cost = sub.add_parser(
        "cost", aliases=["estimate"],
        help="按识别类型 + ROI 估算单次识别成本",
        description="按识别类型 + ROI 估算单次识别成本（识别类型支持简写）",
    )
    cost.add_argument(
        "recognition", metavar="识别类型",
        help="tm / tm-green / ocr / onlyrec / color / color-connected / color-hsv / "
             "feature / feature-orb / feature-brisk / feature-kaze / feature-akaze / "
             "nn-classify / nn-detect / nn",
    )
    cost.add_argument("roi", metavar="ROI面积",
                      help="宽×高（1280x720 / 1280*720 / 1280×720），或图片文件、图片文件夹")
    cost.add_argument("--lines", "--words", "--texts", dest="lines",
                      type=_positive_int, default=None,
                      help="OCR det+rec 的文本行/候选词数（默认 1；每多 1 行/词 +20 ms）")
    cost.add_argument("--templates", type=_positive_int, default=None,
                      help="TemplateMatch 的模板图片数（默认 1；多模板按 512×512 实测约 38 ms/张、按面积同比例）")
    cost.add_argument("--data-dir", type=Path, default=TOOL_DIR / "data",
                      help="JSON 快照目录（默认 tools/recognition-cost/data）")
    cost.add_argument("--json", action="store_true",
                      help="输出机器可读 JSON（results 数组；不打印文本说明）")

    sub.add_parser("selftest", help="纯逻辑自检", description="纯逻辑自检")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = create_argument_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.command == "charts":
        try:
            names = parse_only(args.only, MODULES)
            data_dir = args.data_dir.resolve()
            check_data_dir(data_dir, names)
        except ValueError as exc:
            parser.error(str(exc))
        return render(data_dir, args.out_dir.resolve(), names)
    if args.command in {"cost", "estimate"}:
        try:
            return estimate_cost(args.recognition, args.roi, args.lines, args.templates,
                                 args.data_dir, args.json)
        except ValueError as exc:
            parser.error(str(exc))
    if args.command == "selftest":
        from lib.selftest import run

        return run()
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
