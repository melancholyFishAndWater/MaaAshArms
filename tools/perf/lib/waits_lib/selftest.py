"""waits 的纯逻辑自检：不读真实日志、不碰 git、不建文件。

覆盖：配置归一化与默认值、采样聚合（last_change / settle / 低分）、比较器行拆分、
目标候选排除、推荐分档与置信度、CSV / JSON 形态。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import normalize_node, normalize_wait
from .consts import DEFAULT_THRESHOLD
from .logs import (
    DelayRecord,
    SamplePoint,
    WindowRecord,
    dedupe_records,
    derive_samples,
    parse_ts,
    pick_target,
    sleep_phase,
    split_comparator,
)
from .report import CSV_COLUMNS, build_payload, format_ms, render_csv
from .stats import (
    Analysis,
    Item,
    Metrics,
    confidence_for,
    delay_metrics,
    drift_item,
    floor_step,
    percentile,
    recommend_delay,
    recommend_wait,
    wait_metrics,
)
from .targets import resolve_json_nodes, split_targets

NOW = datetime(2026, 12, 18, 20, 0, 0)


def make_window(
    *,
    node: str = "A",
    phase: str = "post",
    time_ms: int = 1000,
    rate_ms: int = 1000,
    timeout_ms: int = 20_000,
    elapsed_ms: int = 1000,
    ok: bool = True,
    points: list[SamplePoint] | None = None,
) -> WindowRecord:
    points = list(points or [])
    stats = derive_samples(points, elapsed_ms, ok, DEFAULT_THRESHOLD)
    param = {
        "time": time_ms,
        "rate_limit": rate_ms,
        "timeout": timeout_ms,
        "threshold": DEFAULT_THRESHOLD,
        "method": 5,
    }
    return WindowRecord(
        node=node,
        phase=phase,
        task_id=1,
        wf_id=1,
        px="1",
        tx="1",
        source="debug/maafw.log",
        start=NOW,
        end=NOW,
        start_line=1,
        end_line=2,
        elapsed_ms=elapsed_ms,
        ok=ok,
        param=param,
        roi=[0, 0, 10, 10],
        n_samples=len(points),
        changes=stats.changes,
        low_score=stats.low_score,
        scores=stats.scores,
        last_change_ms=stats.last_change_ms,
        settle_ms=stats.settle_ms,
    )


def make_delay(node: str, phase: str, ms: int) -> DelayRecord:
    return DelayRecord(node, phase, ms, 10, NOW, 1, "1", "1", "debug/maafw.log")


def run_selftest() -> int:
    checks: list[tuple[str, bool]] = []

    def check(name: str, condition: bool) -> None:
        checks.append((name, condition))

    number = normalize_wait(1000)
    check(
        "数字形态归一化",
        number is not None
        and number.time_ms == 1000
        and number.form == "number"
        and number.rate_limit_ms == 1000
        and number.threshold == DEFAULT_THRESHOLD
        and number.timeout_ms == 20_000,
    )

    obj = normalize_wait({"time": 500, "target_offset": [-30, -30, 60, 60]})
    check(
        "object 形态归一化",
        obj is not None
        and obj.time_ms == 500
        and obj.form == "object"
        and obj.target == "Self"
        and obj.target_offset == [-30, -30, 60, 60],
    )
    no_time = normalize_wait({"threshold": 0.9})
    check("object 缺 time 取 0", no_time is not None and no_time.time_ms == 0)
    infinite = normalize_wait({"time": 1, "timeout": -1})
    check("timeout=-1 保留", infinite is not None and infinite.timeout_ms == -1)
    check("null 不是等待", normalize_wait(None) is None)

    simple = normalize_node("A", {"action": "Click"}, "a.json", 1)
    check(
        "delay 默认值",
        simple.pre_delay == 200 and simple.post_delay == 200 and simple.repeat_delay == 0,
    )
    check("repeat 默认 1", simple.repeat == 1)
    check("无 action 记 DoNothing", normalize_node("B", {}, "b.json", 1).action == "DoNothing")
    rich = normalize_node(
        "C",
        {
            "action": "Click",
            "pre_delay": 300,
            "post_delay": 3000,
            "repeat": 2,
            "next": ["D", {"name": "[JumpBack]BaseBranchError"}],
        },
        "c.json",
        5,
    )
    check("显式 delay 字段", "pre_delay" in rich.explicit and "post_delay" in rich.explicit)
    check("next 同时收字符串与对象", rich.next == ["D", "[JumpBack]BaseBranchError"])
    check("repeat 显式值", rich.repeat == 2)

    empty = derive_samples([], 1000, True, DEFAULT_THRESHOLD)
    check("空采样 last_change=None", empty.last_change_ms is None and empty.settle_ms is None)

    no_change = derive_samples([SamplePoint(1000, 1.0, 1.0)], 1072, True, DEFAULT_THRESHOLD)
    check(
        "全程静止 → settle=首个采样",
        no_change.changes == 0 and no_change.last_change_ms == 0 and no_change.settle_ms == 1000,
    )

    one_change = derive_samples(
        [SamplePoint(1000, None, 0.2), SamplePoint(2000, 1.0, 1.0)],
        2100,
        True,
        DEFAULT_THRESHOLD,
    )
    check(
        "变化后再稳定 → settle=间隔",
        one_change.changes == 1 and one_change.last_change_ms == 1000 and one_change.settle_ms == 1000,
    )

    two_stable = derive_samples(
        [
            SamplePoint(1000, None, 0.2),
            SamplePoint(2000, 1.0, 1.0),
            SamplePoint(3000, 1.0, 1.0),
        ],
        3100,
        True,
        DEFAULT_THRESHOLD,
    )
    check("settle 取第一次稳定", two_stable.settle_ms == 1000)

    failed = derive_samples([SamplePoint(1000, 1.0, 1.0)], 20_000, False, DEFAULT_THRESHOLD)
    check("失败窗口 settle=None", failed.settle_ms is None and failed.last_change_ms == 0)

    low = derive_samples([SamplePoint(1000, None, 0.71)], 20_000, False, DEFAULT_THRESHOLD)
    check("低分样本计数", low.low_score == 1 and low.changes == 1)
    no_match = derive_samples([SamplePoint(1000, None, 0.2)], 20_000, False, DEFAULT_THRESHOLD)
    check("完全不同不算低分", no_match.low_score == 0)

    stable_line = (
        'ActivityClickGoto_wait_freezes '
        '[all_results_=[{"box":[834,671,49,15],"score":1.000000}]] '
        '[filtered_results_=[{"box":[834,671,49,15],"score":1.000000}]] '
        '[best_result_={"box":[834,671,49,15],"score":1.000000}] [cost=34ms]'
    )
    split = split_comparator(stable_line)
    check(
        "比较器稳定采样",
        split is not None and split[0] == "ActivityClickGoto" and split[1] == 1.0 and split[2] == 1.0,
    )
    change_line = (
        'ActivityClickGoto_wait_freezes [all_results_=[]] [filtered_results_=[]] '
        '[best_result_=null] [cost=9ms]'
    )
    change_split = split_comparator(change_line)
    check("比较器变化采样", change_split is not None and change_split[1] is None)
    context_split = split_comparator(
        'wait_freezes [all_results_=[]] [filtered_results_=[]] [best_result_=null] [cost=1ms]'
    )
    check(
        "Context 的裸 draw_name 归空名",
        context_split is not None and context_split[0] == "",
    )
    check(
        "非等待 draw_name 不入账",
        split_comparator('ActivityClickGoto [all_results_=[]] [filtered_results_=[]] '
                         '[best_result_=null] [cost=1ms]') is None,
    )

    check("目标候选跳过自身", pick_target(["A", "B"], "A") == "B")
    check(
        "目标候选跳过错误兜底",
        pick_target(["BaseBranchError", "BaseErrorNext", "C"], "A") == "C",
    )
    check("目标候选跳过框架节点", pick_target(["@mse/action", "D"], "A") == "D")
    check("没有目标候选", pick_target(["A", "BaseBranchError"], "A") is None)

    check(
        "sleep 归属：动作前 → pre_delay",
        sleep_phase("idle") == "pre_delay" and sleep_phase("pre") == "pre_delay",
    )
    check("sleep 归属：动作块 → repeat_delay", sleep_phase("acting") == "repeat_delay")
    check("sleep 归属：动作后 → post_delay", sleep_phase("after") == "post_delay")

    kept_windows, kept_delays, dropped = dedupe_records(
        [make_window(), make_window(), make_window(node="B")],
        [make_delay("A", "post_delay", 200), make_delay("A", "post_delay", 200)],
    )
    check(
        "重复窗口 / 睡眠记录去重",
        len(kept_windows) == 2 and len(kept_delays) == 1 and dropped == 2,
    )

    check("p90", percentile([100.0, 200.0, 300.0, 400.0], 0.9) == 400.0)
    check("floor_step", floor_step(1999.0) == 1900)
    check("format_ms 秒", format_ms(1400) == "1.4 s" and format_ms(123) == "123 ms")

    click = normalize_node("Click", {"action": "Click", "post_delay": 1000}, "a.json", 1)
    probe = normalize_node("Probe", {}, "b.json", 1)

    insufficient = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics([make_window()]),
        min_samples=3,
        config_mismatch=False,
    )
    check("窗口不足 → insufficient", insufficient.verdict == "insufficient")

    probe_keep = recommend_wait(
        node="Probe",
        config=probe,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics([make_window(node="Probe", points=[SamplePoint(1000, None, 0.2), SamplePoint(2000, 1.0, 1.0)])] * 3),
        min_samples=3,
        config_mismatch=False,
    )
    check(
        "探针按证据判断（keep），理由点明没有 action",
        probe_keep.verdict == "keep" and "没有 action" in "；".join(probe_keep.reasons),
    )

    probe_lower = recommend_wait(
        node="Probe",
        config=probe,
        phase="post",
        time_ms=3000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(
            [
                make_window(
                    node="Probe",
                    time_ms=3000,
                    points=[SamplePoint(1000, None, 0.2), SamplePoint(2000, 1.0, 1.0)],
                )
                for _ in range(3)
            ]
        ),
        min_samples=3,
        config_mismatch=False,
    )
    check("探针 time 偏长 → lower", probe_lower.verdict == "lower")

    probe_static = recommend_wait(
        node="Probe",
        config=probe,
        phase="post",
        time_ms=3000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(
            [
                make_window(
                    node="Probe",
                    time_ms=3000,
                    points=[SamplePoint(1000, 1.0, 1.0), SamplePoint(2000, 1.0, 1.0)],
                )
                for _ in range(3)
            ]
        ),
        min_samples=3,
        config_mismatch=False,
    )
    check(
        "探针全程静止 → remove（等价固定延时）",
        probe_static.verdict == "remove" and "固定" in "；".join(probe_static.reasons),
    )

    lower_windows = [
        make_window(
            time_ms=3000,
            elapsed_ms=3100,
            points=[SamplePoint(1000, None, 0.2), SamplePoint(2000, 1.0, 1.0)],
        )
        for _ in range(3)
    ]
    lowered = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=3000,
        rate_ms=3000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(lower_windows),
        min_samples=3,
        config_mismatch=False,
    )
    check(
        "time 远大于 settle → lower",
        lowered.verdict == "lower" and lowered.time_lo_ms == 1000 and lowered.time_hi_ms == 1000,
    )
    check("lower 有节省估算", lowered.saving_ms == 2000 * 3)

    keep_point = [SamplePoint(1000, None, 0.2), SamplePoint(2000, 1.0, 1.0)]
    kept = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics([make_window(points=keep_point) for _ in range(3)]),
        min_samples=3,
        config_mismatch=False,
    )
    check("time 与 settle 相当 → keep", kept.verdict == "keep")

    single = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(
            [make_window(points=[SamplePoint(1000, 1.0, 1.0)]) for _ in range(3)]
        ),
        min_samples=3,
        config_mismatch=False,
    )
    check("单采样窗口 → insufficient", single.verdict == "insufficient")

    dense_static = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(
            [
                make_window(
                    points=[SamplePoint(1000, 1.0, 1.0), SamplePoint(2000, 1.0, 1.0)]
                )
                for _ in range(3)
            ]
        ),
        min_samples=3,
        config_mismatch=False,
    )
    check("多采样静止 → remove", dense_static.verdict == "remove")

    static_with_fail = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(
            [
                make_window(
                    points=[SamplePoint(1000, 1.0, 1.0), SamplePoint(2000, 1.0, 1.0)]
                )
                for _ in range(3)
            ]
            + [
                make_window(
                    ok=False,
                    elapsed_ms=20_020,
                    timeout_ms=20_000,
                    points=[SamplePoint(1000, 1.0, 1.0), SamplePoint(2000, 1.0, 1.0)],
                )
            ]
        ),
        min_samples=3,
        config_mismatch=False,
    )
    check("静止但有超时窗口 → 不删（keep）", static_with_fail.verdict == "keep")

    raised = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=500,
        rate_ms=500,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics([
            make_window(
                time_ms=500,
                rate_ms=500,
                elapsed_ms=3100,
                points=[SamplePoint(1000, None, 0.2), SamplePoint(3000, 1.0, 1.0)],
            )
        ] * 3),
        min_samples=3,
        config_mismatch=False,
    )
    check("time 短于 settle → raise", raised.verdict == "raise" and raised.time_lo_ms == 2000)

    fix = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics([
            make_window(
                ok=False,
                elapsed_ms=20_020,
                timeout_ms=20_000,
                points=[SamplePoint(1000, None, 0.8)] * 5,
            )
        ] * 3),
        min_samples=3,
        config_mismatch=False,
    )
    check("失败 + 低分 → fix_target", fix.verdict == "fix_target")

    no_score = recommend_wait(
        node="A",
        config=click,
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics(
            [
                make_window(ok=False, elapsed_ms=20_020, timeout_ms=20_000)
                for _ in range(3)
            ]
        ),
        min_samples=3,
        config_mismatch=False,
    )
    check(
        "失败但没有采样 → insufficient",
        no_score.verdict == "insufficient" and no_score.confidence == "low",
    )

    drop = recommend_wait(
        node="A",
        config=normalize_node(
            "A", {"action": "Click", "post_wait_freezes": 1000, "post_delay": 1000}, "a.json", 1
        ),
        phase="post",
        time_ms=1000,
        rate_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        metrics=wait_metrics([
            make_window(points=[SamplePoint(1000, None, 0.2), SamplePoint(2000, 1.0, 1.0)])
        ] * 3),
        min_samples=3,
        config_mismatch=False,
    )
    check("keep 且同时有 delay → drop_delay", drop.verdict == "drop_delay" and drop.delay_ms == 200)
    check("wait 行不重复计 delay 节省", drop.saving_ms == 0)

    high = confidence_for("wait", Metrics(windows=10, samples=30), False, 3)
    medium = confidence_for("wait", Metrics(windows=5, samples=5), False, 3)
    low = confidence_for("wait", Metrics(windows=10, samples=30), True, 3)
    check("置信度分档", high == "high" and medium == "medium" and low == "low")

    delay_records = [make_delay("Probe", "post_delay", 3000) for _ in range(6)]
    probe_drop = recommend_delay(
        probe, "post_delay", 3000, delay_metrics(delay_records), 3, has_wait=False, wait_fails=0
    )
    check("探针 delay → drop_delay", probe_drop.verdict == "drop_delay" and probe_drop.delay_ms == 200)
    click_delay = recommend_delay(
        click, "post_delay", 1000, delay_metrics([make_delay("Click", "post_delay", 1000)] * 6),
        3, has_wait=False, wait_fails=0,
    )
    check("Click 独有 delay → keep", click_delay.verdict == "keep")

    default_click = normalize_node("Click", {"action": "Click"}, "a.json", 1)
    drift = drift_item(
        default_click,
        "post_delay",
        default_click.post_delay,
        delay_metrics([make_delay("Click", "post_delay", 3000)] * 6),
        3,
    )
    check(
        "配置默认但日志睡 3000 → 漂移 insufficient",
        drift.verdict == "insufficient" and drift.config_mismatch,
    )

    explicit_drift = recommend_delay(
        probe,
        "post_delay",
        3000,
        delay_metrics([make_delay("Probe", "post_delay", 200)] * 6),
        3,
        has_wait=False,
        wait_fails=0,
    )
    check(
        "显式 3000 / 日志 200 → 版本漂移 insufficient",
        explicit_drift.verdict == "insufficient" and explicit_drift.config_mismatch,
    )

    item = Item(
        node="A",
        kind="wait",
        phase="post",
        time_ms=1000,
        rate_limit_ms=1000,
        timeout_ms=20_000,
        threshold=DEFAULT_THRESHOLD,
        form="number",
        config=click,
        config_mismatch=False,
        verdict="keep",
        confidence="high",
        needs_ab=False,
        evidence=[{"file": "debug/maafw.log", "line": 69}],
    )
    analysis = Analysis(
        files=[],
        items=[item],
        warnings=[],
        pipeline_files=1,
        pipeline_nodes=1,
        windows=1,
        ok=1,
        fail=0,
        samples=1,
    )
    payload = build_payload(analysis, ["debug/maafw.log"], True)
    check(
        "JSON 顶层键",
        {"schema_version", "algo_version", "files", "nodes", "warnings"} <= set(payload),
    )
    node_payload = payload["nodes"][0]
    check(
        "节点负载含 recommendation/confidence/evidence",
        {"recommendation", "confidence", "evidence"} <= set(node_payload),
    )
    csv_text = render_csv(analysis)
    check("CSV 有表头与一行", csv_text.count("\n") == 2 and "node" in CSV_COLUMNS)
    check("parse_ts", parse_ts("2026-12-18 20:00:00.123") == NOW.replace(microsecond=123000))

    logs, nodes, jsons = split_targets(
        ["escort.json", "battle/*.json", "TaskEntrust", "debug/maafw.log"]
    )
    check(
        "位置参数分类：JSON / 节点 / 旧日志",
        jsons == ["escort.json", "battle/*.json"]
        and nodes == ["TaskEntrust"]
        and logs == ["debug/maafw.log"],
    )
    json_nodes, json_warnings = resolve_json_nodes(
        ["escort.json", "battle/*.json"],
        Path("pipeline"),
        {"escort.json": {"A": {}}, "battle/battle.json": {"B": {}}},
    )
    check(
        "pipeline JSON 目标取节点",
        json_nodes == {"A", "B"} and not json_warnings,
    )
    try:
        resolve_json_nodes(["missing.json"], Path("pipeline"), {"escort.json": {"A": {}}})
    except ValueError:
        missing_ok = True
    else:
        missing_ok = False
    check("pipeline JSON 目标匹配不到报错", missing_ok)

    failed_checks = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'ok  ' if ok else 'FAIL'}  {name}")
    print(f"selftest: {len(checks) - len(failed_checks)}/{len(checks)} 通过")
    return 0 if not failed_checks else 1
