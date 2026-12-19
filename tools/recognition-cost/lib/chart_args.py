"""`charts` 子命令的纯参数校验：不依赖 matplotlib，可在 `.venv` 自检。

`cli.py` 在 import 任何 `plot_*.py` 之前调用这里，保证空 `--only`、未知组、
不存在的 `--data-dir`、缺 JSON 快照都变成清晰的 argparse 错误，而不是静默 exit 0
或原始 `FileNotFoundError` traceback。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path


# 每个图表组需要读取的 JSON 快照（文件名相对 --data-dir）
DATA_FILES: dict[str, tuple[str, ...]] = {
    "lines": ("tm_roi.json", "ocr_roi.json"),
    "compare": ("tm_roi.json", "ocr_roi.json"),
    "counts": ("counts_roi.json",),
    "color": ("color_roi.json",),
    "feature": ("feature_roi.json",),
    "nn": ("nn_roi.json",),
}


def parse_only(text: str, modules: Mapping[str, str]) -> list[str]:
    """解析 `--only`：空串/未知组报 ValueError；重复组按首次出现去重。"""
    names = [name.strip() for name in text.split(",") if name.strip()]
    if not names:
        raise ValueError(f"--only 不能为空；可用组：{','.join(modules)}")
    unknown = [name for name in names if name not in modules]
    if unknown:
        raise ValueError(f"未知图表组：{','.join(unknown)}（可用：{','.join(modules)}）")
    unique: list[str] = []
    for name in names:
        if name not in unique:
            unique.append(name)
    return unique


def check_data_dir(data_dir: Path, names: Sequence[str],
                   data_files: Mapping[str, Sequence[str]] = DATA_FILES) -> None:
    """输入目录与所选组需要的 JSON 快照必须齐全；缺什么一次报全。"""
    if not data_dir.is_dir():
        raise ValueError(f"数据目录不存在或不是目录：{data_dir}")
    missing = sorted({name for group in names for name in data_files[group]
                      if not (data_dir / name).is_file()})
    if missing:
        raise ValueError(f"数据目录缺少 JSON 快照：{', '.join(missing)}（{data_dir}）")
