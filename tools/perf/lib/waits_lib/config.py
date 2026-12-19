"""读当前 pipeline 的等待配置：递归 JSONC、数字/object 归一化、默认值补齐。

日志里的 `WaitFreezes.Starting` 只带 `param{time, rate_limit, threshold, timeout, method}`，
不带 `target` / `target_offset`，也区分不出「纯数字」与「object」两种写法；形态与当前配置
只能从 `assets/resource/pipeline/**/*.json` 读。默认值按 MaaFW v5.15 源码，不读
`default_pipeline.json`（它当前只覆盖了 `rate_limit`，且会随运行版本变）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from tools._pipeline_state import PIPELINE_REL, git, revision_before, strip_jsonc

from .consts import (
    DEFAULT_POST_DELAY,
    DEFAULT_PRE_DELAY,
    DEFAULT_RATE_LIMIT,
    DEFAULT_REPEAT,
    DEFAULT_REPEAT_DELAY,
    DEFAULT_THRESHOLD,
    DEFAULT_TIMEOUT,
    DEFAULT_WAIT_TIME,
)

log = logging.getLogger("tools.perf.waits")


@dataclass(frozen=True)
class WaitSetting:
    """一份 `*_wait_freezes` 归一化后的配置。"""

    time_ms: int
    rate_limit_ms: int
    threshold: float
    timeout_ms: int
    target: Any
    target_offset: list[int] | None
    form: str  # number | object


@dataclass(frozen=True)
class NodeSetting:
    name: str
    file: str
    line: int
    action: str
    recognition: str
    next: list[str]
    pre_wait: WaitSetting | None
    post_wait: WaitSetting | None
    repeat_wait: WaitSetting | None
    pre_delay: int
    post_delay: int
    repeat_delay: int
    repeat: int
    explicit: tuple[str, ...]

    def wait_for(self, phase: str) -> WaitSetting | None:
        if phase == "pre":
            return self.pre_wait
        if phase == "post":
            return self.post_wait
        if phase == "repeat":
            return self.repeat_wait
        return None

    def delay_for(self, phase: str) -> int | None:
        if phase == "pre_delay":
            return self.pre_delay
        if phase == "post_delay":
            return self.post_delay
        if phase == "repeat_delay":
            return self.repeat_delay
        return None


def _number(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _as_float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def normalize_wait(value: Any) -> WaitSetting | None:
    """数字 / object → `WaitSetting`；null 或其它类型返回 None。

    object 缺 `time` 时取 0（`PipelineParser::parse_wait_freezes_value` 的实际行为，
    不是 schema / 文档写的 1）；数字形态的 `time` 就是数字本身。
    """
    if isinstance(value, dict):
        target = value.get("target", "Self")
        offset = value.get("target_offset")
        return WaitSetting(
            time_ms=_number(value.get("time"), DEFAULT_WAIT_TIME),
            rate_limit_ms=_number(value.get("rate_limit"), DEFAULT_RATE_LIMIT),
            threshold=_as_float(value.get("threshold"), DEFAULT_THRESHOLD),
            timeout_ms=_number(value.get("timeout"), DEFAULT_TIMEOUT),
            target=target,
            target_offset=offset if isinstance(offset, list) else None,
            form="object",
        )
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return WaitSetting(
            time_ms=int(value),
            rate_limit_ms=DEFAULT_RATE_LIMIT,
            threshold=DEFAULT_THRESHOLD,
            timeout_ms=DEFAULT_TIMEOUT,
            target="Self",
            target_offset=None,
            form="number",
        )
    return None


def _next_names(value: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(value, list):
        return names
    for entry in value:
        if isinstance(entry, str):
            names.append(entry)
        elif isinstance(entry, dict):
            name = entry.get("name")
            if isinstance(name, str):
                names.append(name)
    return names


_NODE_KEY_RE = re.compile(r'^[ \t]*"([^"]+)"\s*:', re.MULTILINE)


def _node_lines(text: str) -> dict[str, int]:
    """一次扫描得到「顶层键名 → 行号」；逐节点 `re.search` 在 348 个节点时是 O(n²)。"""
    lines: dict[str, int] = {}
    line = 1
    previous = 0
    for match in _NODE_KEY_RE.finditer(text):
        line += text.count("\n", previous, match.start())
        previous = match.start()
        lines.setdefault(match.group(1), line)
    return lines


def normalize_node(
    name: str, raw: dict[str, Any], file: str, line: int
) -> NodeSetting:
    explicit: list[str] = []
    for key in ("pre_delay", "post_delay", "repeat_delay"):
        if key in raw:
            explicit.append(key)
    for key in ("pre_wait_freezes", "post_wait_freezes", "repeat_wait_freezes"):
        if key in raw:
            explicit.append(key)
    return NodeSetting(
        name=name,
        file=file,
        line=line,
        action=str(raw.get("action") or "DoNothing"),
        recognition=str(raw.get("recognition") or "DirectHit"),
        next=_next_names(raw.get("next")),
        pre_wait=normalize_wait(raw.get("pre_wait_freezes")),
        post_wait=normalize_wait(raw.get("post_wait_freezes")),
        repeat_wait=normalize_wait(raw.get("repeat_wait_freezes")),
        pre_delay=_number(raw.get("pre_delay"), DEFAULT_PRE_DELAY),
        post_delay=_number(raw.get("post_delay"), DEFAULT_POST_DELAY),
        repeat_delay=_number(raw.get("repeat_delay"), DEFAULT_REPEAT_DELAY),
        repeat=_number(raw.get("repeat"), DEFAULT_REPEAT),
        explicit=tuple(explicit),
    )


def load_pipeline(
    root: Path,
) -> tuple[dict[str, NodeSetting], dict[str, dict[str, dict[str, Any]]], list[str]]:
    """递归读 `root/**/*.json`，返回 `(节点名 → 配置, 模块 → 节点定义, 警告)`。"""
    settings: dict[str, NodeSetting] = {}
    modules: dict[str, dict[str, dict[str, Any]]] = {}
    warnings: list[str] = []
    if not root.is_dir():
        return settings, modules, [f"pipeline 目录不存在：{root}"]

    for path in sorted(root.rglob("*.json")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            data = json.loads(strip_jsonc(text))
        except (OSError, ValueError) as exc:
            warnings.append(f"读不了 {path.as_posix()}：{exc}")
            continue
        if not isinstance(data, dict):
            warnings.append(f"{path.as_posix()} 顶层不是对象，跳过")
            continue
        module: dict[str, dict[str, Any]] = {}
        rel = path.relative_to(root).as_posix()
        node_lines = _node_lines(text)
        for name, node in data.items():
            if not isinstance(node, dict):
                continue
            module[name] = node
            if name in settings:
                warnings.append(
                    f"节点名重复：{name}（{settings[name].file} 与 {rel}），保留前者"
                )
                continue
            settings[name] = normalize_node(name, node, rel, node_lines.get(name, 0))
        modules[rel] = module
    return settings, modules, warnings


def log_revision(repo: Path, start: datetime) -> str:
    """日志起点之前最后一次改 pipeline 的提交号（前 8 位）；查不到返回空串。"""
    rev = revision_before(repo, start)
    return rev[:8] if rev else ""


def log_revisions(repo: Path, starts: list[datetime | None]) -> list[str]:
    """一次 `git log` 给多份日志各取「起点之前最后一次改 pipeline」的修订号。

    `revision_before` 每次都要起一个 git 进程（Windows 上约 0.25 s），多日志时
    按文件重复调用占掉 `waits` 总耗时的一大块；提交列表只取一次，再按时间挑。
    任何异常都退回逐文件调用 `log_revision`。
    """
    if not starts:
        return []
    wanted = [start for start in starts if start is not None]
    if not wanted:
        return ["" for _ in starts]
    if len(set(wanted)) <= 1:
        rev = log_revision(repo, wanted[0])
        return [rev if start is not None else "" for start in starts]
    code, output = git(repo, "log", "--format=%H %cI", "--", PIPELINE_REL)
    commits: list[tuple[str, datetime]] = []
    if code == 0:
        for line in output.splitlines():
            revision, _, stamp = line.partition(" ")
            if not revision or not stamp:
                continue
            try:
                when = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            commits.append((revision, when))
    if not commits:
        return [log_revision(repo, start) if start is not None else "" for start in starts]
    result: list[str] = []
    for start in starts:
        if start is None:
            result.append("")
            continue
        aware = start.astimezone()
        found = next((revision for revision, when in commits if when <= aware), "")
        result.append(found[:8])
    return result
