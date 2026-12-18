"""窗口聚合、推荐规则与置信度。纯逻辑，不读文件。

口径（与 `tools/perf/docs/waits.md` 一致）：

* 逐节点统计按 `(节点, phase, 事件里的 param.time)` 分组；同一个节点跨日志 `time` 不同
  （版本漂移）时不混算，各自给结论。
* `settle` = 最后一次「检测到变化」到第一次「判定不变」的采样间隔，是日志能证明的
  最短稳定时长；推荐 `time` 取它的 p50–p90。
* 失败窗口只统计「未收敛」，不给数值：低分样本占比高 → `fix_target`，否则 → `remove`；
  连续动画等满 timeout 时加 `time` 不会收敛。
* 任何非 `keep` 结论都标 `needs_ab`：日志不能证明更短的 delay / 更短的等待安全。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import NodeSetting
from .consts import (
    CONF_HIGH_SAMPLES,
    CONF_HIGH_WINDOWS,
    CONF_MEDIUM_SAMPLES,
    CONF_MEDIUM_WINDOWS,
    COARSE_MARGIN_MS,
    DEFAULT_POST_DELAY,
    DEFAULT_PRE_DELAY,
    DEFAULT_REPEAT_DELAY,
    DELAY_DRIFT_MS,
    EVIDENCE_LIMIT,
    LOW_SCORE_SHARE,
    LOWER_MARGIN_MS,
    RAISE_MARGIN_MS,
    REC_STEP_MS,
    STATIC_SHARE,
)
from .logs import DelayRecord, FileScan, WindowRecord

DEFAULT_DELAY = {
    "pre_delay": DEFAULT_PRE_DELAY,
    "post_delay": DEFAULT_POST_DELAY,
    "repeat_delay": DEFAULT_REPEAT_DELAY,
}


@dataclass
class Metrics:
    windows: int = 0
    ok: int = 0
    fail: int = 0
    samples: int = 0
    elapsed_total_ms: int = 0
    elapsed_p50_ms: float = 0.0
    elapsed_p90_ms: float = 0.0
    settle_p50_ms: float = 0.0
    settle_p90_ms: float = 0.0
    settle_n: int = 0
    dense_ok: int = 0
    change_rate: float = 0.0
    static_share: float = 0.0
    low_score_share: float = 0.0
    overhead_p50_ms: float = 0.0
    coarse_idle: int = 0
    coarse_real: int = 0
    coarse_timeout: int = 0
    target_windows: int = 0
    target_fail_windows: int = 0
    target_hit_p50_ms: float = 0.0
    sleeps: int = 0
    sleep_p50_ms: float = 0.0
    sleep_p90_ms: float = 0.0
    sleep_total_ms: int = 0


@dataclass
class Item:
    node: str
    kind: str  # wait | delay
    phase: str
    time_ms: int
    rate_limit_ms: int
    timeout_ms: int
    threshold: float
    form: str
    config: NodeSetting | None
    config_mismatch: bool
    verdict: str
    confidence: str
    needs_ab: bool
    reasons: list[str] = field(default_factory=list)
    time_lo_ms: int | None = None
    time_hi_ms: int | None = None
    rate_limit_hint_ms: int | None = None
    delay_ms: int | None = None
    metrics: Metrics = field(default_factory=Metrics)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    saving_ms: int = 0


@dataclass
class FileInfo:
    path: Path
    rev: str
    scan: FileScan


@dataclass
class Analysis:
    files: list[FileInfo]
    items: list[Item]
    warnings: list[str]
    pipeline_files: int
    pipeline_nodes: int
    windows: int
    ok: int
    fail: int
    samples: int

    @property
    def saving_ms(self) -> int:
        return sum(item.saving_ms for item in self.items)

    @property
    def insufficient(self) -> int:
        return sum(1 for item in self.items if item.verdict == "insufficient")


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * ratio))]


def floor_step(value: float, step: int = REC_STEP_MS) -> int:
    if value <= 0:
        return 0
    return int(value // step) * step


def _common(values: list[int]) -> int:
    if not values:
        return 0
    return Counter(values).most_common(1)[0][0]


def _common_float(values: list[float]) -> float:
    if not values:
        return 0.0
    return Counter(values).most_common(1)[0][0]


def wait_metrics(windows: list[WindowRecord]) -> Metrics:
    ok = [window for window in windows if window.ok]
    fail = [window for window in windows if not window.ok]
    samples = sum(window.n_samples for window in windows)
    changes = sum(window.changes for window in windows)
    low = sum(window.low_score for window in windows)
    elapsed = [float(window.elapsed_ms) for window in windows]
    dense_ok = [window for window in ok if window.n_samples >= 2]
    settles = [
        float(window.settle_ms) for window in dense_ok if window.settle_ms is not None
    ]
    overhead = [
        float(window.elapsed_ms - (window.last_change_ms or 0) - (window.settle_ms or 0))
        for window in dense_ok
        if window.settle_ms is not None and window.last_change_ms is not None
    ]
    static_ok = [window for window in dense_ok if window.changes == 0]
    targets = [window for window in windows if window.target is not None]
    hit_delays = [
        float(window.target_first_hit_ms)
        for window in windows
        if window.target_first_hit_ms is not None
    ]

    coarse_idle = 0
    coarse_real = 0
    coarse_timeout = 0
    for window in windows:
        time_ms = window.time_ms
        rate_ms = min(window.rate_limit_ms, time_ms) if time_ms > 0 else 0
        if window.ok:
            if window.elapsed_ms <= time_ms + rate_ms + COARSE_MARGIN_MS:
                coarse_idle += 1
            else:
                coarse_real += 1
        elif window.elapsed_ms >= window.timeout_ms - COARSE_MARGIN_MS:
            coarse_timeout += 1

    return Metrics(
        windows=len(windows),
        ok=len(ok),
        fail=len(fail),
        samples=samples,
        elapsed_total_ms=sum(window.elapsed_ms for window in windows),
        elapsed_p50_ms=percentile(elapsed, 0.5),
        elapsed_p90_ms=percentile(elapsed, 0.9),
        settle_p50_ms=percentile(settles, 0.5),
        settle_p90_ms=percentile(settles, 0.9),
        settle_n=len(settles),
        dense_ok=len(dense_ok),
        change_rate=(changes / samples) if samples else 0.0,
        static_share=(len(static_ok) / len(dense_ok)) if dense_ok else 0.0,
        low_score_share=(low / samples) if samples else 0.0,
        overhead_p50_ms=percentile(overhead, 0.5),
        coarse_idle=coarse_idle,
        coarse_real=coarse_real,
        coarse_timeout=coarse_timeout,
        target_windows=len(targets),
        target_fail_windows=sum(1 for window in targets if window.target_fails > 0),
        target_hit_p50_ms=percentile(hit_delays, 0.5),
    )


def delay_metrics(records: list[DelayRecord]) -> Metrics:
    values = [float(record.ms) for record in records]
    return Metrics(
        sleeps=len(records),
        sleep_p50_ms=percentile(values, 0.5),
        sleep_p90_ms=percentile(values, 0.9),
        sleep_total_ms=sum(record.ms for record in records),
    )


def recommendation_range(metrics: Metrics) -> tuple[int | None, int | None]:
    if metrics.settle_n == 0:
        return None, None
    lo = max(REC_STEP_MS, floor_step(metrics.settle_p50_ms))
    hi = max(lo, floor_step(metrics.settle_p90_ms - REC_STEP_MS))
    return lo, hi


def confidence_for(
    item_kind: str, metrics: Metrics, mismatch: bool, min_samples: int
) -> str:
    if item_kind == "wait":
        windows = metrics.windows
        samples = metrics.samples
    else:
        windows = metrics.sleeps
        samples = metrics.sleeps
    if windows < min_samples:
        return "none"
    if mismatch:
        return "low"
    if windows >= CONF_HIGH_WINDOWS and samples >= CONF_HIGH_SAMPLES:
        return "high"
    if windows >= CONF_MEDIUM_WINDOWS and samples >= CONF_MEDIUM_SAMPLES:
        return "medium"
    return "low"


def recommend_wait(
    *,
    node: str,
    config: NodeSetting | None,
    phase: str,
    time_ms: int,
    rate_ms: int,
    timeout_ms: int,
    threshold: float,
    metrics: Metrics,
    min_samples: int,
    config_mismatch: bool,
) -> Item:
    action = config.action if config is not None else ""
    wait_setting = config.wait_for(phase) if config is not None else None
    item = Item(
        node=node,
        kind="wait",
        phase=phase,
        time_ms=time_ms,
        rate_limit_ms=rate_ms,
        timeout_ms=timeout_ms,
        threshold=threshold,
        form=(wait_setting.form if wait_setting is not None else "unknown"),
        config=config,
        config_mismatch=config_mismatch,
        verdict="keep",
        confidence="medium",
        needs_ab=False,
        metrics=metrics,
    )

    if metrics.windows < min_samples:
        item.verdict = "insufficient"
        item.confidence = "none"
        item.reasons.append(
            f"窗口 {metrics.windows} 个 < min-samples {min_samples}，不给数值"
        )
        return item

    probe = action == "DoNothing"
    if probe:
        item.reasons.append(
            "节点没有 action（探针）：等待不影响动作，只延后下一轮派发；按 ROI 证据判断等待本身"
        )

    if metrics.ok == 0:
        if metrics.samples == 0:
            item.verdict = "insufficient"
            item.confidence = "low"
            item.reasons.append(
                f"{metrics.windows} 个窗口全部未收敛，但没有逐帧 score（save_draw 未开），"
                "只能按事件粗分，不给原因与数值"
            )
            return item
        item.needs_ab = True
        if metrics.low_score_share >= LOW_SCORE_SHARE:
            item.verdict = "fix_target"
            item.reasons.append(
                f"{metrics.windows} 个窗口全部未收敛（{metrics.coarse_timeout} 次接近 timeout）；"
                f"{metrics.low_score_share:.0%} 的采样是「有候选但低于 threshold」，"
                "先核对 ROI/target 与遮挡，加 time 不会收敛"
            )
        else:
            item.verdict = "remove"
            item.saving_ms = metrics.elapsed_total_ms
            item.reasons.append(
                f"{metrics.windows} 个窗口全部未收敛（{metrics.coarse_timeout} 次接近 timeout）；"
                "画面持续变化，加 time 不会收敛，等待只消耗 timeout"
            )
        return item

    if metrics.samples == 0:
        item.verdict = "insufficient"
        item.confidence = "low"
        item.reasons.append(
            f"没有逐帧 score（save_draw 未开），只能按事件粗分："
            f"疑似空转 {metrics.coarse_idle}、有变化 {metrics.coarse_real}、"
            f"超时 {metrics.coarse_timeout}"
        )
        return item

    if metrics.dense_ok == 0:
        item.verdict = "insufficient"
        item.confidence = "low"
        item.reasons.append(
            "成功窗口里没有 ≥2 个逐帧采样：单帧只能证明采样那一刻静止，"
            "不能证明整个等待期内没有变化"
        )
        return item

    note = ""
    if metrics.target_windows and metrics.target_fail_windows * 2 >= metrics.target_windows:
        note = (
            f"下一步目标在等待结束后仍有命中前失败（"
            f"{metrics.target_fail_windows}/{metrics.target_windows} 个窗口）"
        )

    if metrics.static_share >= STATIC_SHARE:
        static_note = (
            f"{metrics.ok} 个成功窗口的 ROI 从首帧到结束没有检测到变化"
            f"（变化采样 {metrics.change_rate:.0%}）"
        )
        blockers: list[str] = []
        if metrics.fail:
            blockers.append(f"另有 {metrics.fail} 个窗口超时未收敛")
        if note:
            blockers.append(note)
        if blockers:
            item.verdict = "keep"
            item.reasons.append(
                f"{static_note}，但{'；'.join(blockers)}；先核对失败原因，不要直接删"
            )
        else:
            item.verdict = "remove"
            item.needs_ab = True
            item.saving_ms = metrics.elapsed_total_ms
            if probe:
                item.reasons.append(
                    f"{static_note}；探针没有 action，这段等待等价于固定 {time_ms} ms 延时，"
                    "若只是限速/冷却改用 post_delay 或上游 rate_limit"
                )
            else:
                item.reasons.append(f"{static_note}；等待是纯空转，建议 A/B 删除")
        return item

    lo, hi = recommendation_range(metrics)
    item.time_lo_ms, item.time_hi_ms = lo, hi
    if lo is None or hi is None:
        item.verdict = "insufficient"
        item.confidence = "low"
        item.reasons.append("没有可用的稳定间隔样本")
        return item

    if note:
        item.reasons.append(note)

    if time_ms > metrics.settle_p90_ms + LOWER_MARGIN_MS:
        item.verdict = "lower"
        item.needs_ab = True
        item.reasons.append(
            f"time={time_ms} 比观察到的稳定间隔（p50 {metrics.settle_p50_ms:.0f} ms、"
            f"p90 {metrics.settle_p90_ms:.0f} ms）多 {time_ms - hi} ms"
        )
        item.saving_ms = (time_ms - hi) * metrics.ok
        if hi < rate_ms:
            item.rate_limit_hint_ms = hi
    elif time_ms + RAISE_MARGIN_MS < metrics.settle_p50_ms:
        item.verdict = "raise"
        item.needs_ab = True
        item.reasons.append(
            f"time={time_ms} 短于观察到的稳定间隔（p50 {metrics.settle_p50_ms:.0f} ms），"
            "等待可能在画面稳定前结束"
        )
    else:
        item.reasons.append(
            f"time 与观察到的稳定间隔相当（p50 {metrics.settle_p50_ms:.0f} ms、"
            f"p90 {metrics.settle_p90_ms:.0f} ms）"
        )

    if metrics.fail:
        item.reasons.append(f"另有 {metrics.fail} 个窗口超时未收敛")

    delay_field = {"pre": "pre_delay", "post": "post_delay"}.get(phase, "")
    if delay_field and config is not None:
        delay_ms = config.delay_for(delay_field)
        if (
            wait_setting is not None
            and wait_setting.time_ms > 0
            and delay_ms is not None
            and delay_ms > DEFAULT_DELAY[delay_field]
        ):
            if item.verdict in ("keep", "lower", "raise"):
                item.verdict = "drop_delay"
                item.needs_ab = True
            item.delay_ms = DEFAULT_DELAY[delay_field]
            item.reasons.append(
                f"节点同时有 {delay_field}={delay_ms}：先删显式 delay"
                f"（回到默认 {DEFAULT_DELAY[delay_field]} ms），保留 wait_freezes"
            )
    return item


def recommend_delay(
    config: NodeSetting,
    phase: str,
    configured_ms: int,
    metrics: Metrics,
    min_samples: int,
    has_wait: bool,
    wait_fails: int,
) -> Item:
    item = Item(
        node=config.name,
        kind="delay",
        phase=phase,
        time_ms=configured_ms,
        rate_limit_ms=0,
        timeout_ms=0,
        threshold=0.0,
        form="number",
        config=config,
        config_mismatch=abs(metrics.sleep_p50_ms - configured_ms) > DELAY_DRIFT_MS,
        verdict="keep",
        confidence="medium",
        needs_ab=False,
        metrics=metrics,
        delay_ms=configured_ms,
    )
    if metrics.sleeps < min_samples:
        item.verdict = "insufficient"
        item.confidence = "none"
        item.reasons.append(f"睡眠样本 {metrics.sleeps} 个 < min-samples {min_samples}")
        return item

    item.confidence = confidence_for("delay", metrics, item.config_mismatch, min_samples)
    if item.config_mismatch:
        item.reasons.append(
            f"日志里实际睡 {metrics.sleep_p50_ms:.0f} ms，与当前配置 {configured_ms} ms 不符"
        )
        if (
            configured_ms > DEFAULT_DELAY[phase] + DELAY_DRIFT_MS
            and metrics.sleep_p50_ms <= DEFAULT_DELAY[phase] + DELAY_DRIFT_MS
        ):
            item.verdict = "insufficient"
            item.confidence = "low"
            item.reasons.append(
                "日志实际接近默认值、当前配置是显式值：运行版本或 pipeline_override 与工作区不同，"
                "先确认版本再谈删减"
            )
            return item

    if config.action == "DoNothing":
        item.verdict = "drop_delay"
        item.needs_ab = True
        item.delay_ms = DEFAULT_DELAY.get(phase, DEFAULT_POST_DELAY)
        item.saving_ms = (configured_ms - item.delay_ms) * metrics.sleeps
        item.reasons.append(
            "探针没有 action：延迟只降低轮询频率，限速应写在上游 Branch 的 rate_limit"
        )
    elif has_wait:
        item.verdict = "drop_delay"
        item.needs_ab = True
        item.delay_ms = DEFAULT_DELAY.get(phase, DEFAULT_POST_DELAY)
        item.saving_ms = (configured_ms - item.delay_ms) * metrics.sleeps
        item.reasons.append("节点同时有 wait_freezes：先删显式 delay，保留等待")
    else:
        extra = ""
        if wait_fails:
            extra = (
                f"；同节点另有 {wait_fails} 个未收敛等待窗口，"
                "先修 ROI/target 而不是调延迟"
            )
        item.reasons.append(
            "日志只能证明睡眠实际发生，不能证明删掉后下一步仍命中；缩减需要 A/B" + extra
        )
    return item


def drift_item(
    config: NodeSetting,
    phase: str,
    configured_ms: int,
    metrics: Metrics,
    min_samples: int,
) -> Item:
    """当前配置是默认值、日志却睡了另一个数：只报漂移，不给建议。"""
    item = Item(
        node=config.name,
        kind="delay",
        phase=phase,
        time_ms=configured_ms,
        rate_limit_ms=0,
        timeout_ms=0,
        threshold=0.0,
        form="number",
        config=config,
        config_mismatch=True,
        verdict="insufficient",
        confidence="low" if metrics.sleeps >= min_samples else "none",
        needs_ab=False,
        metrics=metrics,
    )
    item.reasons.append(
        f"当前配置 {phase}={configured_ms}（默认值），日志实际睡 "
        f"p50 {metrics.sleep_p50_ms:.0f} ms；运行版本或 pipeline_override 与工作区不同，"
        "看不出是否显式配置，不给建议"
    )
    return item


def select_evidence(windows: list[WindowRecord]) -> list[dict[str, Any]]:
    chosen: list[WindowRecord] = []
    fails = sorted(
        (window for window in windows if not window.ok),
        key=lambda window: window.elapsed_ms,
        reverse=True,
    )
    oks = sorted(
        (window for window in windows if window.ok),
        key=lambda window: window.elapsed_ms,
        reverse=True,
    )
    for window in fails[:2] + oks + fails[2:]:
        if window not in chosen:
            chosen.append(window)
        if len(chosen) >= EVIDENCE_LIMIT:
            break
    return [
        {
            "file": window.source,
            "line": window.start_line,
            "end_line": window.end_line,
            "task_id": window.task_id,
            "wf_id": window.wf_id,
            "phase": window.phase,
            "time_ms": window.time_ms,
            "elapsed": window.elapsed_ms,
            "ok": window.ok,
            "samples": window.n_samples,
            "changes": window.changes,
            "last_change_ms": window.last_change_ms,
            "settle_ms": window.settle_ms,
            "start": window.start.isoformat(sep=" ", timespec="milliseconds"),
            "target": window.target,
            "target_hits": window.target_hits,
            "target_fails": window.target_fails,
            "target_first_hit_ms": window.target_first_hit_ms,
            "target_first_fail_ms": window.target_first_fail_ms,
        }
        for window in chosen
    ]


def select_delay_evidence(records: list[DelayRecord]) -> list[dict[str, Any]]:
    chosen = sorted(records, key=lambda record: record.ts)[:EVIDENCE_LIMIT]
    return [
        {
            "file": record.source,
            "line": record.line,
            "task_id": record.task_id,
            "ms": record.ms,
            "at": record.ts.isoformat(sep=" ", timespec="milliseconds"),
        }
        for record in chosen
    ]


def build_items(
    windows: list[WindowRecord],
    delays: list[DelayRecord],
    settings: dict[str, NodeSetting],
    min_samples: int,
    warnings: list[str],
) -> list[Item]:
    items: list[Item] = []

    grouped: dict[tuple[str, str, int], list[WindowRecord]] = {}
    for window in windows:
        grouped.setdefault((window.node, window.phase, window.time_ms), []).append(window)

    for (node, phase, time_ms), group in sorted(grouped.items()):
        config = settings.get(node)
        config_wait = config.wait_for(phase) if config is not None else None
        mismatch = config is not None and (
            config_wait is None or config_wait.time_ms != time_ms
        )
        metrics = wait_metrics(group)
        item = recommend_wait(
            node=node,
            config=config,
            phase=phase,
            time_ms=time_ms,
            rate_ms=_common([window.rate_limit_ms for window in group]),
            timeout_ms=_common([window.timeout_ms for window in group]),
            threshold=_common_float([window.threshold for window in group]),
            metrics=metrics,
            min_samples=min_samples,
            config_mismatch=mismatch,
        )
        if mismatch:
            if config_wait is None:
                item.reasons.append("当前配置里这个 phase 没有等待（运行版本可能不同）")
            else:
                item.reasons.append(
                    f"事件 time={time_ms}，当前配置 time={config_wait.time_ms}"
                )
        item.confidence = confidence_for(
            "wait", metrics, mismatch or config is None, min_samples
        )
        item.evidence = select_evidence(group)

        items.append(item)

    delay_groups: dict[tuple[str, str], list[DelayRecord]] = {}
    for record in delays:
        delay_groups.setdefault((record.node, record.phase), []).append(record)

    wait_phase = {"pre_delay": "pre", "post_delay": "post", "repeat_delay": "repeat"}
    for (node, phase), records in sorted(delay_groups.items()):
        config = settings.get(node)
        if config is None:
            continue
        configured = config.delay_for(phase)
        if configured is None:
            continue
        metrics = delay_metrics(records)
        if (
            configured <= DEFAULT_DELAY[phase]
            and abs(metrics.sleep_p50_ms - configured) <= DELAY_DRIFT_MS
        ):
            continue
        wait_setting = config.wait_for(wait_phase.get(phase, ""))
        has_wait = wait_setting is not None and wait_setting.time_ms > 0
        wait_fails = sum(1 for window in windows if window.node == node and not window.ok)
        item = (
            drift_item(config, phase, configured, metrics, min_samples)
            if configured <= DEFAULT_DELAY[phase]
            else recommend_delay(
                config, phase, configured, metrics, min_samples, has_wait, wait_fails
            )
        )
        item.evidence = select_delay_evidence(records)
        items.append(item)

    return items


def build_analysis(
    files: list[FileInfo],
    windows: list[WindowRecord],
    delays: list[DelayRecord],
    settings: dict[str, NodeSetting],
    min_samples: int,
    warnings: list[str],
    pipeline_files: int,
) -> Analysis:
    items = build_items(windows, delays, settings, min_samples, warnings)
    unknown = sorted({item.node for item in items if item.config is None})
    if unknown:
        sample = "、".join(unknown[:10]) + ("…" if len(unknown) > 10 else "")
        warnings.append(
            f"{len(unknown)} 个节点不在当前 pipeline 里，配置无法对照：{sample}"
        )
    ok = sum(1 for window in windows if window.ok)
    return Analysis(
        files=files,
        items=items,
        warnings=warnings,
        pipeline_files=pipeline_files,
        pipeline_nodes=len(settings),
        windows=len(windows),
        ok=ok,
        fail=len(windows) - ok,
        samples=sum(window.n_samples for window in windows),
    )
