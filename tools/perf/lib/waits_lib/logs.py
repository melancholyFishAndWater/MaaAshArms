"""从 `maafw.log` 读等待证据：WaitFreezes 窗口、逐帧 score、sleep 归属、下一步候选。

只认 EventDispatcher 的 `!!!OnEventNotify!!!` 行；`ctx_event_sink` 是同一事件的镜像，
`debug/agent/maafw.log` 也是镜像，两者都不参与统计。这里只做解析与聚合，不做判定。

四类输入（都按行流式读，不把整份日志载入内存）：

* `Node.WaitFreezes.*` —— 窗口的起止、`elapsed`、`param`、`phase`；按 `(Px, wf_id)` 配对。
* `TemplateComparator::analyze` —— 窗口内的逐帧 score；`best_result_=null` 表示这一帧
  与「最近一次变化帧」不同，即检测到变化。按 `(Px, Tx)` 与当前打开的窗口归属。
* `TaskBase::sleep` —— `pre_delay` / `post_delay` / `repeat_delay` 的实际睡眠；
  行里没有节点名，按同一线程上 `Node.Recognition.Succeeded` → `Node.Action.Starting`
  → `TaskBase::run_action action` → `Node.Action.*` → `PipelineTask node done` 的状态机归属。
* `Node.NextList.*` / `Node.Recognition.*` —— 下一步目标候选（`next` 里首个非自身、非兜底）
  的首次命中、命中前失败数。
"""

from __future__ import annotations

import json
import logging
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .consts import (
    ACTION,
    ACTION_NODE,
    COMPARATOR,
    CONTEXT_PHASES,
    DEFAULT_THRESHOLD,
    ERROR_NEXT_PREFIXES,
    LINE,
    LOW_SCORE_FLOOR,
    NEXT_LIST,
    NODE_DONE,
    PIPELINE_NODE,
    RECOGNITION,
    SLEEP,
    TARGET_MAX_GAP_MS,
    WAIT_DRAW_SUFFIX,
    WAIT_FREEZES,
)

log = logging.getLogger("tools.perf.waits")


@dataclass
class SamplePoint:
    """一次 `TemplateComparator` 采样。`score is None` = 与最近变化帧不同（画面在变）。"""

    at_ms: int
    score: float | None
    top_score: float


@dataclass
class SampleStats:
    changes: int
    low_score: int
    scores: list[float]
    last_change_ms: int | None
    settle_ms: int | None


@dataclass
class WindowRecord:
    node: str
    phase: str
    task_id: int
    wf_id: int
    px: str
    tx: str
    source: str
    start: datetime
    end: datetime
    start_line: int
    end_line: int
    elapsed_ms: int
    ok: bool
    param: dict[str, Any]
    roi: list[int] | None
    n_samples: int = 0
    changes: int = 0
    low_score: int = 0
    scores: list[float] = field(default_factory=list)
    last_change_ms: int | None = None
    settle_ms: int | None = None
    target: str | None = None
    target_hits: int = 0
    target_fails: int = 0
    target_first_hit_ms: int | None = None
    target_first_fail_ms: int | None = None

    @property
    def time_ms(self) -> int:
        return int(self.param.get("time") or 0)

    @property
    def rate_limit_ms(self) -> int:
        return int(self.param.get("rate_limit") or 0)

    @property
    def threshold(self) -> float:
        return float(self.param.get("threshold") or DEFAULT_THRESHOLD)

    @property
    def timeout_ms(self) -> int:
        return int(self.param.get("timeout") or 0)


@dataclass
class DelayRecord:
    node: str
    phase: str
    ms: int
    line: int
    ts: datetime
    task_id: int
    px: str
    tx: str
    source: str


@dataclass
class Dispatch:
    """一次 `next` 评估：父节点、候选表、目标候选的命中/失败。"""

    parent: str
    task_id: int
    px: str
    tx: str
    start: datetime
    candidates: list[str]
    target: str | None
    hits: int = 0
    fails: int = 0
    first_hit: datetime | None = None
    first_fail: datetime | None = None
    ok: bool | None = None


@dataclass
class FileScan:
    path: Path
    size: int
    windows: list[WindowRecord] = field(default_factory=list)
    delays: list[DelayRecord] = field(default_factory=list)
    dispatches: list[Dispatch] = field(default_factory=list)
    lines: int = 0
    matched: int = 0
    skipped: int = 0
    malformed: int = 0
    context_events: int = 0
    orphan_events: int = 0
    unclosed: int = 0
    duplicate_events: int = 0
    stray_samples: int = 0
    unattributed_sleeps: int = 0
    unattributed_ms: int = 0
    first_ts: datetime | None = None
    last_ts: datetime | None = None

    @property
    def samples(self) -> int:
        return sum(window.n_samples for window in self.windows)

    @property
    def ok_windows(self) -> int:
        return sum(1 for window in self.windows if window.ok)


@dataclass
class _ThreadState:
    stage: str = "idle"  # idle | pre | acting | after
    node: str = ""
    task_id: int = 0
    pending_pre: list[tuple[int, int, datetime]] = field(default_factory=list)
    stack: list[tuple[str, str, int]] = field(default_factory=list)


@dataclass
class _OpenWindow:
    node: str
    phase: str
    task_id: int
    wf_id: int
    px: str
    tx: str
    source: str
    start: datetime
    start_line: int
    param: dict[str, Any]
    threshold: float
    roi: list[int] | None
    points: list[SamplePoint] = field(default_factory=list)


def parse_ts(text: str) -> datetime:
    return datetime.fromisoformat(text)


def load_details(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def derive_samples(
    points: list[SamplePoint], elapsed_ms: int, ok: bool, threshold: float
) -> SampleStats:
    """窗口内采样 → `last_change` / `settle` / 低分样本数。

    * `last_change_ms`：最后一次「检测到变化」的采样相对窗口起点的位置；
      一次变化都没有时为 0（画面从首帧就静止），没有采样时为 `None`。
    * `settle_ms`：最后一次变化之后、第一次判定「不变」的采样与它的间隔；
      成功窗口才有意义。采样间隔是 `rate = min(rate_limit, time)`，所以这是
      日志能给出的「最短已稳定时长」。
    * `low_score`：`best_result_=null` 但 `all_results_` 里有 `>= LOW_SCORE_FLOOR`
      且低于 `threshold` 的样本——画面没怎么变、只是不够像，和「完全在变」是两种原因。
    """
    changes = 0
    low = 0
    scores: list[float] = []
    last_change: int | None = None
    for point in points:
        if point.score is None:
            changes += 1
            last_change = point.at_ms
            if LOW_SCORE_FLOOR <= point.top_score < threshold:
                low += 1
        else:
            scores.append(point.score)

    settle: int | None = None
    if ok and points:
        anchor = 0 if last_change is None else last_change
        first_stable = next(
            (point.at_ms for point in points if point.score is not None and point.at_ms > anchor),
            None,
        )
        if first_stable is not None:
            settle = first_stable - anchor
    if last_change is None and points:
        last_change = 0
    return SampleStats(
        changes=changes,
        low_score=low,
        scores=scores,
        last_change_ms=last_change,
        settle_ms=settle,
    )


def split_comparator(body: str) -> tuple[str, float | None, float] | None:
    """`TemplateComparator::analyze` 的正文 → `(节点名, best 分数或 None, all 最高分)`。

    节点名取自 `draw_name`（`<节点>_wait_freezes`）；`Context.wait_freezes` 的
    draw_name 是裸 `wait_freezes`，返回空名（调用方会跳过）。
    """
    match = COMPARATOR.match(body)
    if match is None:
        return None
    draw = match.group("draw")
    if draw == "wait_freezes":
        name = ""
    elif draw.endswith(WAIT_DRAW_SUFFIX):
        name = draw[: -len(WAIT_DRAW_SUFFIX)]
    else:
        return None

    best_text = match.group("best")
    score: float | None = None
    if best_text != "null":
        try:
            best = json.loads(best_text)
        except ValueError:
            return None
        if not isinstance(best, dict):
            return None
        score = _float(best.get("score"), 0.0)

    top = 0.0
    try:
        all_results = json.loads(match.group("all"))
    except ValueError:
        all_results = []
    if isinstance(all_results, list):
        for item in all_results:
            if isinstance(item, dict):
                top = max(top, _float(item.get("score"), 0.0))
    return name, score, top


def pick_target(candidates: list[str], parent: str) -> str | None:
    """`next` 里首个非自身、非错误兜底、非框架伪节点的候选。"""
    for name in candidates:
        if not name or name == parent:
            continue
        if name.startswith(ERROR_NEXT_PREFIXES):
            continue
        if name.startswith("@"):
            continue
        return name
    return None


def sleep_phase(stage: str) -> str:
    """同线程状态 → 这条 `TaskBase::sleep` 属于哪个 delay。

    `pre_delay` 在 `Node.Action.Starting` 之前、`post_delay` 在 `Node.Action.*` 之后，
    动作块里只剩 `repeat_delay`（`TaskBase::run_action` 的循环里没有别的 sleep）。
    """
    if stage == "acting":
        return "repeat_delay"
    if stage == "after":
        return "post_delay"
    return "pre_delay"


def dedupe_records(
    windows: list[WindowRecord], delays: list[DelayRecord]
) -> tuple[list[WindowRecord], list[DelayRecord], int]:
    """去掉同一日志内的重复行与跨日志重叠的窗口 / 睡眠记录。"""
    seen: set[tuple[str, str, str, int, int, datetime]] = set()
    kept_windows: list[WindowRecord] = []
    dropped = 0
    for window in windows:
        key = (
            window.px,
            window.node,
            window.phase,
            window.task_id,
            window.wf_id,
            window.start,
        )
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        kept_windows.append(window)
    seen_delay: set[tuple[str, str, str, datetime, int]] = set()
    kept_delays: list[DelayRecord] = []
    for record in delays:
        key = (record.px, record.tx, record.node, record.ts, record.ms)
        if key in seen_delay:
            dropped += 1
            continue
        seen_delay.add(key)
        kept_delays.append(record)
    return kept_windows, kept_delays, dropped


def _candidate_names(details: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for entry in details.get("list") or []:
        if isinstance(entry, dict):
            name = entry.get("name")
            if isinstance(name, str):
                out.append(name)
        elif isinstance(entry, str):
            out.append(entry)
    return out


def scan_file(
    path: Path, since: datetime | None = None, until: datetime | None = None
) -> FileScan:
    """流式扫一份日志；`since` / `until` 只保留窗口、候选与睡眠在此区间内的事件。"""
    result = FileScan(path=path, size=path.stat().st_size)
    threads: dict[tuple[str, str], _ThreadState] = {}
    open_wf: dict[tuple[str, int], _OpenWindow] = {}
    open_thread: dict[tuple[str, str], int] = {}
    open_dispatch: dict[tuple[str, str], Dispatch] = {}

    def thread_of(px: str, tx: str) -> _ThreadState:
        state = threads.get((px, tx))
        if state is None:
            state = _ThreadState()
            threads[(px, tx)] = state
        return state

    def close_window(
        kind: str, px: str, tx: str, details: dict[str, Any], ts: datetime, lineno: int
    ) -> None:
        wf_id = _int(details.get("wf_id"))
        window = open_wf.pop((px, wf_id), None)
        if window is None:
            result.orphan_events += 1
            return
        if open_thread.get((px, tx)) == wf_id:
            open_thread.pop((px, tx), None)
        elapsed = _int(details.get("elapsed"))
        if elapsed <= 0:
            elapsed = max(0, int((ts - window.start).total_seconds() * 1000))
        ok = kind == "Succeeded"
        stats = derive_samples(window.points, elapsed, ok, window.threshold)
        result.windows.append(
            WindowRecord(
                node=window.node,
                phase=window.phase,
                task_id=window.task_id,
                wf_id=window.wf_id,
                px=window.px,
                tx=window.tx,
                source=window.source,
                start=window.start,
                end=ts,
                start_line=window.start_line,
                end_line=lineno,
                elapsed_ms=elapsed,
                ok=ok,
                param=window.param,
                roi=window.roi,
                n_samples=len(window.points),
                changes=stats.changes,
                low_score=stats.low_score,
                scores=stats.scores,
                last_change_ms=stats.last_change_ms,
                settle_ms=stats.settle_ms,
            )
        )

    def flush_pending(state: _ThreadState) -> None:
        if not state.pending_pre:
            return
        result.unattributed_sleeps += len(state.pending_pre)
        result.unattributed_ms += sum(ms for ms, _line, _ts in state.pending_pre)
        state.pending_pre.clear()

    def handle_event(body: str, ts: datetime, lineno: int, px: str, tx: str) -> None:
        wait_match = WAIT_FREEZES.search(body)
        if wait_match is not None:
            kind, detail_text = wait_match.groups()
            details = load_details(detail_text)
            if details is None:
                result.malformed += 1
                return
            name = str(details.get("name") or "")
            phase = str(details.get("phase") or "")
            if phase in CONTEXT_PHASES or not name:
                result.context_events += 1
                return
            if kind == "Starting":
                wf_id = _int(details.get("wf_id"))
                param = details.get("param")
                if not isinstance(param, dict):
                    param = {}
                roi = details.get("roi")
                if (px, wf_id) in open_wf:
                    result.duplicate_events += 1
                    open_wf.pop((px, wf_id), None)
                open_wf[(px, wf_id)] = _OpenWindow(
                    node=name,
                    phase=phase,
                    task_id=_int(details.get("task_id")),
                    wf_id=wf_id,
                    px=px,
                    tx=tx,
                    source=str(result.path),
                    start=ts,
                    start_line=lineno,
                    param=param,
                    threshold=_float(param.get("threshold"), DEFAULT_THRESHOLD),
                    roi=roi if isinstance(roi, list) else None,
                )
                open_thread[(px, tx)] = wf_id
            else:
                close_window(kind, px, tx, details, ts, lineno)
            return

        next_match = NEXT_LIST.search(body)
        if next_match is not None:
            kind, detail_text = next_match.groups()
            details = load_details(detail_text)
            if details is None:
                result.malformed += 1
                return
            parent = str(details.get("name") or "")
            task_id = _int(details.get("task_id"))
            key = (px, tx)
            if kind == "Starting":
                previous = open_dispatch.pop(key, None)
                if previous is not None and previous.ok is None:
                    previous.ok = False
                candidates = _candidate_names(details)
                open_dispatch[key] = Dispatch(
                    parent=parent,
                    task_id=task_id,
                    px=px,
                    tx=tx,
                    start=ts,
                    candidates=candidates,
                    target=pick_target(candidates, parent),
                )
            else:
                dispatch = open_dispatch.pop(key, None)
                if dispatch is not None and dispatch.task_id == task_id:
                    dispatch.ok = kind == "Succeeded"
                    result.dispatches.append(dispatch)
            return

        reco_match = RECOGNITION.search(body)
        if reco_match is not None:
            kind, detail_text = reco_match.groups()
            details = load_details(detail_text)
            if details is None:
                result.malformed += 1
                return
            name = str(details.get("name") or "")
            dispatch = open_dispatch.get((px, tx))
            if dispatch is not None and dispatch.target == name:
                if kind == "Succeeded":
                    if dispatch.first_hit is None:
                        dispatch.first_hit = ts
                    dispatch.hits += 1
                elif kind == "Failed":
                    if dispatch.first_fail is None:
                        dispatch.first_fail = ts
                    dispatch.fails += 1
            state = thread_of(px, tx)
            state.task_id = _int(details.get("task_id"))
            if kind == "Succeeded":
                state.stage = "pre"
                state.node = name
                flush_pending(state)
            return

        action_match = ACTION.search(body)
        if action_match is not None:
            kind, detail_text = action_match.groups()
            details = load_details(detail_text)
            if details is None:
                result.malformed += 1
                return
            name = str(details.get("name") or "")
            state = thread_of(px, tx)
            state.task_id = _int(details.get("task_id"))
            # `Context.run_action` 的嵌套动作事件 name 为空，沿用当前节点，不要清空
            effective = name or state.node
            if kind == "Starting":
                if effective:
                    for ms, line, stamp in state.pending_pre:
                        result.delays.append(
                            DelayRecord(
                                effective, "pre_delay", ms, line, stamp, state.task_id, px, tx, str(result.path)
                            )
                        )
                state.pending_pre.clear()
                state.stage = "acting"
                state.node = effective
            else:
                state.stage = "after"
                if name:
                    state.node = name
            return

        action_node_match = ACTION_NODE.search(body)
        if action_node_match is not None:
            kind, detail_text = action_node_match.groups()
            details = load_details(detail_text)
            if details is None:
                result.malformed += 1
                return
            name = str(details.get("name") or "")
            state = thread_of(px, tx)
            if kind == "Starting":
                state.stack.append((state.stage, state.node, state.task_id))
                state.stage = "pre"
                state.node = name
                state.task_id = _int(details.get("task_id"))
            else:
                flush_pending(state)
                if state.stack:
                    state.stage, state.node, state.task_id = state.stack.pop()
            return

        pipeline_match = PIPELINE_NODE.search(body)
        if pipeline_match is not None:
            kind, _detail_text = pipeline_match.groups()
            if kind == "Failed":
                state = thread_of(px, tx)
                flush_pending(state)
                state.stage = "idle"
                state.node = ""
            return

        result.skipped += 1

    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for lineno, raw in enumerate(handle, 1):
            result.lines += 1
            if (
                "OnEventNotify" not in raw
                and "TaskBase::sleep" not in raw
                and "TemplateComparator" not in raw
                and "node done" not in raw
            ):
                continue
            match = LINE.match(raw.rstrip("\r\n"))
            if match is None:
                result.skipped += 1
                continue
            ts_text, _level, px, tx, _file, func, raw_body = match.groups()
            ts = parse_ts(ts_text)
            # 时间窗不能在这里按行砍：WaitFreezes 的 Starting 可能早于 --since，
            # 结束事件可能晚于 --until；先按完整事件流配对，最后再按窗口起止筛。
            result.matched += 1
            if result.first_ts is None:
                result.first_ts = ts
            result.last_ts = ts
            body = raw_body.strip()

            if "!!!OnEventNotify!!!" in body:
                handle_event(body, ts, lineno, px, tx)
                continue

            if func.endswith("TaskBase::sleep"):
                sleep_match = SLEEP.match(body)
                if sleep_match is None:
                    continue
                ms = int(sleep_match.group(1))
                state = thread_of(px, tx)
                phase = sleep_phase(state.stage)
                if phase == "pre_delay":
                    state.pending_pre.append((ms, lineno, ts))
                elif ms > 0 and state.node:
                    # repeat_delay 的默认值是 0，`sleep(0)` 也会打一行，不计入成本
                    result.delays.append(
                        DelayRecord(state.node, phase, ms, lineno, ts, state.task_id, px, tx, str(path))
                    )
                continue

            if func.endswith("TemplateComparator::analyze"):
                split = split_comparator(body)
                if split is None:
                    result.malformed += 1
                    continue
                node, score, top = split
                wf_id = open_thread.get((px, tx))
                window = None if wf_id is None else open_wf.get((px, wf_id))
                if window is None:
                    result.stray_samples += 1
                    continue
                if not node or node != window.node:
                    result.stray_samples += 1
                    continue
                at_ms = max(0, int((ts - window.start).total_seconds() * 1000))
                window.points.append(SamplePoint(at_ms=at_ms, score=score, top_score=top))
                continue

            if "PipelineTask node done" in body:
                done_match = NODE_DONE.search(body)
                if done_match is None:
                    continue
                task_id = _int(done_match.group(2))
                state = thread_of(px, tx)
                flush_pending(state)
                state.stage = "idle"
                state.node = ""
                state.task_id = task_id
                continue

    result.unclosed = len(open_wf)
    if since is not None or until is not None:
        lo = since or datetime.min
        hi = until or datetime.max
        result.windows = [
            window
            for window in result.windows
            if window.start <= hi and window.end >= lo
        ]
        result.delays = [
            record
            for record in result.delays
            if lo <= record.ts <= hi
        ]
    return result


def attach_targets(windows: list[WindowRecord], dispatches: list[Dispatch]) -> None:
    """把「等待结束之后那次 `next` 评估」的目标候选指标挂到窗口上。"""
    grouped: dict[tuple[str, str, str, int], list[Dispatch]] = {}
    for dispatch in dispatches:
        grouped.setdefault(
            (dispatch.px, dispatch.tx, dispatch.parent, dispatch.task_id), []
        ).append(dispatch)

    cache: dict[tuple[str, str, str, int], tuple[list[datetime], list[Dispatch]]] = {}
    for key, items in grouped.items():
        items.sort(key=lambda item: item.start)
        cache[key] = ([item.start for item in items], items)

    for window in windows:
        entry = cache.get((window.px, window.tx, window.node, window.task_id))
        if entry is None:
            continue
        starts, items = entry
        position = bisect_left(starts, window.end)
        if position >= len(items):
            continue
        dispatch = items[position]
        gap_ms = int((dispatch.start - window.end).total_seconds() * 1000)
        if gap_ms < 0 or gap_ms > TARGET_MAX_GAP_MS:
            continue
        window.target = dispatch.target
        window.target_hits = dispatch.hits
        window.target_fails = dispatch.fails
        if dispatch.first_hit is not None:
            window.target_first_hit_ms = int(
                (dispatch.first_hit - window.end).total_seconds() * 1000
            )
        if dispatch.first_fail is not None:
            window.target_first_fail_ms = int(
                (dispatch.first_fail - window.end).total_seconds() * 1000
            )
