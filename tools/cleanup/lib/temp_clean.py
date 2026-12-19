"""`temp/` 的保留策略：删掉超过 N 天的文件，再清掉空目录。

只处理"文件年龄"，不猜哪些目录是缓存：忽略目录由配置给（见 `config.py` 的默认值与
`tools/cleanup/config.json`）。不跟随符号链接 / 目录联接；被忽略的子树整个不进入。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .fs import human_size, is_link, make_writable


@dataclass
class CleanReport:
    removed_files: list[Path] = field(default_factory=list)
    removed_dirs: list[Path] = field(default_factory=list)
    freed_bytes: int = 0
    failed: list[tuple[Path, OSError]] = field(default_factory=list)

    @property
    def freed_text(self) -> str:
        return human_size(self.freed_bytes)


def _under_ignored(rel: Path, ignore: set[str]) -> bool:
    folded = {name.casefold() for name in ignore}
    return any(part.casefold() in folded for part in rel.parts)


def clean(
    root: Path,
    days: int,
    ignore: set[str],
    dry_run: bool,
    now: float | None = None,
) -> CleanReport:
    """删 `root` 下 mtime 早于 `days` 天的文件，再自底向上删空目录。

    `dry_run=True` 时只统计，不落盘（空目录按本次计划删除文件/子目录后的状态模拟）。
    """
    report = CleanReport()
    if is_link(root):
        report.failed.append(
            (root, OSError("清理起点是符号链接/目录联接，拒绝跟随"))
        )
        return report
    cutoff = (now if now is not None else time.time()) - days * 86400
    ignore_folded = {name.casefold() for name in ignore}
    visited: list[Path] = []
    removed_file_paths: set[Path] = set()
    planned_dirs: set[Path] = set()

    def on_error(exc: OSError) -> None:
        path = Path(exc.filename) if exc.filename else root
        report.failed.append((path, exc))

    for dirpath, dirnames, filenames in os.walk(
        root, topdown=True, onerror=on_error
    ):
        current = Path(dirpath)
        keep: list[str] = []
        for name in dirnames:
            child = current / name
            if name.casefold() in ignore_folded or is_link(child):
                continue  # 忽略目录的整棵子树都不进入；链接不跟随
            keep.append(name)
        dirnames[:] = keep
        visited.append(current)

        for name in filenames:
            path = current / name
            try:
                stat = path.lstat()
            except OSError as exc:
                report.failed.append((path, exc))
                continue
            if stat.st_mtime >= cutoff:
                continue
            if not dry_run:
                try:
                    # 文件符号链接：chmod 会跟到目标，可能改掉工作区外的权限；
                    # 只删链接本身，链接目标保持原样。
                    if not is_link(path):
                        make_writable(path)
                    path.unlink()
                except OSError as exc:
                    report.failed.append((path, exc))
                    continue
            removed_file_paths.add(path)
            report.removed_files.append(path.relative_to(root))
            report.freed_bytes += stat.st_size

    # 自底向上删空目录；`visited` 已经排除了被忽略的子树。
    # dry-run 不能只看磁盘现状：目录里的过期文件这次会被删掉，所以按“本次计划
    # 删除的文件/子目录”判断，否则会少报一层即将变空的父目录。
    def will_be_empty(current: Path) -> bool:
        try:
            entries = list(current.iterdir())
        except OSError as exc:
            report.failed.append((current, exc))
            return False
        for entry in entries:
            if entry in removed_file_paths or entry in planned_dirs:
                continue
            return False
        return True

    for current in sorted(visited, key=lambda p: len(p.parts), reverse=True):
        if current == root:
            continue
        rel = current.relative_to(root)
        if _under_ignored(rel, ignore):
            continue
        if not will_be_empty(current):
            continue
        try:
            if not dry_run:
                make_writable(current)
                current.rmdir()
        except OSError as exc:
            report.failed.append((current, exc))
            continue
        planned_dirs.add(current)
        report.removed_dirs.append(rel)

    return report
