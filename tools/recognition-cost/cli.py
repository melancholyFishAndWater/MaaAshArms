#!/usr/bin/env python
"""tools/recognition-cost 的统一入口：渲染识别成本图表。

    python tools/recognition-cost/cli.py charts
    python tools/recognition-cost/cli.py charts --only lines,counts
    python tools/recognition-cost/cli.py selftest

`charts` 从 `--data-dir`（默认本目录 `data/`）读六份 JSON 快照，把 18 张 PNG 写到
`--out-dir`（默认 `temp/recognition-cost/charts/`）。`selftest` 只跑纯逻辑断言，不写文件。
"""

from __future__ import annotations

import argparse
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


def _load(name: str):
    import importlib

    return importlib.import_module(MODULES[name])


def render(data_dir: Path, out_dir: Path, only: Sequence[str]) -> int:
    os.environ["RECOGNITION_COST_DATA"] = str(data_dir)
    os.environ["RECOGNITION_COST_CHARTS"] = str(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in only:
        _load(name).main()
    return 0


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog or "python tools/recognition-cost/cli.py",
        description="识别成本图表：把 JSON 快照渲染成 PNG。",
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

    sub.add_parser("selftest", help="纯逻辑自检", description="纯逻辑自检")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = create_argument_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.command == "charts":
        names = [name.strip() for name in args.only.split(",") if name.strip()]
        unknown = [name for name in names if name not in MODULES]
        if unknown:
            parser.error(f"未知图表组：{','.join(unknown)}")
        return render(args.data_dir.resolve(), args.out_dir.resolve(), names)
    if args.command == "selftest":
        from lib.selftest import run

        return run()
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())