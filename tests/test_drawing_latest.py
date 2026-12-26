"""tools/drawing `latest` 的任务失败归属与 Tasker 成功收尾回归。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from tools.drawing.lib.flowlog.logparse import scan_tasks
from tools.drawing.lib.latest import collect_candidates, pick_candidates


def _line(ts: str, message: str) -> str:
    return (
        f"[{ts}][INF][Px1][Tx1][Tasker.cpp][L1][run] {message}\n"
    )


def test_latest_failed_does_not_steal_next_task_on_error(tmp_path: Path) -> None:
    debug = tmp_path / "debug"
    debug.mkdir()
    log = debug / "maafw.log"
    log.write_text(
        _line("2026-12-25 10:00:00.000", 'task start: [cb_detail={"entry":"TaskA","task_id":1}]')
        + _line("2026-12-25 10:00:01.000", 'PipelineTask node done [result={"name":"NodeA","completed":true}] [task_id_=1]')
        + _line("2026-12-25 10:03:00.000", 'task start: [cb_detail={"entry":"TaskB","task_id":2}]')
        + _line("2026-12-25 10:04:00.000", 'PipelineTask node done [result={"name":"NodeB","completed":false}] [task_id_=2]'),
        encoding="utf-8",
    )
    on_error = debug / "on_error" / "2026.12.25-10.04.00.000_B1.png"
    on_error.parent.mkdir()
    on_error.write_bytes(b"")

    candidates = collect_candidates([str(log)], days=0)
    picked = pick_candidates(candidates, failed=True)

    assert picked
    assert picked[0].task.entry == "TaskB"
    by_entry = {item.task.entry: item for item in candidates}
    assert by_entry["TaskA"].is_failed is False
    assert by_entry["TaskB"].is_failed is True


def test_scan_tasks_consumes_tasker_success(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _line("2026-12-25 10:00:00.000", 'task start: [cb_detail={"entry":"TaskGift","task_id":7}]')
        + _line("2026-12-25 10:01:00.000", 'PipelineTask node done [result={"name":"NodeGift","completed":true}] [task_id_=7]')
        + _line("2026-12-25 10:02:00.000", '[msg=Tasker.Task.Succeeded] [details={"task_id":7,"entry":"TaskGift"}]'),
        encoding="utf-8",
    )

    refs = scan_tasks(str(log))

    assert len(refs) == 1
    assert refs[0].ret is True
    assert refs[0].entry == "TaskGift"
    assert refs[0].end_ts == datetime(2026, 12, 25, 10, 2)
