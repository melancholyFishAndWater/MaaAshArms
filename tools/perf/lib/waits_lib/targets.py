"""`waits` 的位置参数与默认日志位置。

位置参数是「pipeline JSON 或节点名」，不再要求日志：

- `*.json` / `battle/*.json`：在 `--pipeline-dir` 下按相对路径或文件名匹配，取这些文件的节点；
- 其它值：节点名；
- 传路径或 `*.log`：兼容旧用法，按日志处理。

日志默认从本地 release（`D:/MaaAshArms/debug`）与 AUTO-MAS 托管
（`D:/AUTO-MAS/data/mfw/*/debug`）发现；显式日志用 `--logs`。
"""

from __future__ import annotations

import fnmatch
import glob
import json
from pathlib import Path
from typing import Any

from tools._pipeline_state import strip_jsonc

from .consts import DEFAULT_LOG_GLOBS


def default_log_dirs() -> list[str]:
    """默认日志目录：本地 release 与 AUTO-MAS 托管实例的 `debug/`，只返回存在的目录。"""
    found: list[str] = []
    seen: set[str] = set()
    for pattern in DEFAULT_LOG_GLOBS:
        for item in sorted(glob.glob(pattern)):
            path = Path(item)
            if not path.is_dir():
                continue
            try:
                key = str(path.resolve()).casefold()
            except OSError:
                key = str(path).casefold()
            if key in seen:
                continue
            seen.add(key)
            found.append(str(path))
    return found


def _looks_like_json(value: str) -> bool:
    return value.strip().casefold().endswith(".json")


def _looks_like_log(value: str) -> bool:
    text = value.strip()
    if not text:
        return False
    if text.casefold().endswith(".log"):
        return True
    if "/" in text or "\\" in text:
        return True
    try:
        return Path(text).is_dir()
    except OSError:
        return False


def split_targets(values: list[str]) -> tuple[list[str], list[str], list[str]]:
    """位置参数 → (旧式日志路径, 节点名, pipeline JSON)。"""
    logs: list[str] = []
    nodes: list[str] = []
    jsons: list[str] = []
    for value in values:
        text = value.strip()
        if not text:
            continue
        if _looks_like_json(text):
            jsons.append(text)
        elif _looks_like_log(text):
            logs.append(text)
        else:
            nodes.append(text)
    return logs, nodes, jsons


def _match_module(pattern: str, module_paths: list[str]) -> list[str]:
    norm = pattern.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if any(ch in norm for ch in "*?["):
        return [rel for rel in module_paths if fnmatch.fnmatchcase(rel, norm)]
    return [rel for rel in module_paths if rel == norm or Path(rel).name == norm]


def read_node_names(path: Path) -> set[str]:
    """读一个 pipeline JSON(C) 的顶层节点名；读不了返回空集。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(strip_jsonc(text))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict):
        return set()
    return {name for name, value in data.items() if isinstance(value, dict)}


def resolve_json_nodes(
    patterns: list[str],
    pipeline_dir: Path,
    modules: dict[str, dict[str, dict[str, Any]]],
) -> tuple[set[str], list[str]]:
    """pipeline JSON 目标 → 节点名集合，返回 (节点, 提示)；匹配不到抛 `ValueError`。"""
    nodes: set[str] = set()
    warnings: list[str] = []
    paths = sorted(modules)
    for pattern in patterns:
        matched = _match_module(pattern, paths)
        if matched:
            for rel in matched:
                nodes.update(modules[rel])
            if len(matched) > 1:
                sample = "、".join(matched[:6]) + ("…" if len(matched) > 6 else "")
                warnings.append(
                    f"pipeline JSON 目标 {pattern} 匹配 {len(matched)} 个文件："
                    + sample
                )
            continue
        if any(ch in pattern for ch in "*?["):
            files = [Path(item) for item in sorted(glob.glob(pattern))]
            files = [path for path in files if path.is_file()]
            if files:
                for path in files:
                    nodes.update(read_node_names(path))
                continue
        path = Path(pattern)
        try:
            is_file = path.is_file()
        except OSError:
            is_file = False
        if is_file:
            names = read_node_names(path)
            if not names:
                warnings.append(f"pipeline JSON 没有读出节点：{path}")
            nodes.update(names)
            continue
        raise ValueError(
            f"没有匹配的 pipeline JSON：{pattern}（按 {pipeline_dir} 下的相对路径或文件名匹配，"
            "也可传一个存在的 .json 文件）"
        )
    return nodes, warnings
