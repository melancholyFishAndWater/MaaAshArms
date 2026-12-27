"""drawing `scan_tasks` 的事件总线兼容与任务实例拆分回归。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from tools.drawing.lib.cases.cli import instance_window
from tools.drawing.lib.flowlog import cli as flow_cli
from tools.drawing.lib.flowlog.logparse import TaskRef, scan_tasks
from tools.drawing.lib.latest import collect_candidates


def _line(ts: str, message: str, px: str = "Px1") -> str:
    return f"[{ts}][INF][{px}][Tx1][EventDispatcher.hpp][L65][notify] {message}\n"


def _start(ts: str, tid: int = 7, entry: str = "TaskA", px: str = "Px1") -> str:
    return _line(ts, f'task start: [cb_detail={{"entry":"{entry}","task_id":{tid}}}]', px)


def _done(ts: str, tid: int = 7, px: str = "Px1") -> str:
    return _line(
        ts,
        f'PipelineTask node done [result={{"name":"N","completed":true}}] [task_id_={tid}]',
        px,
    )


def _end(ts: str, tid: int = 7, entry: str = "TaskA", ret: bool = True, px: str = "Px1") -> str:
    return _line(
        ts,
        f'task end: [cb_detail={{"entry":"{entry}","task_id":{tid}}}] [ret={str(ret).lower()}]',
        px,
    )


def _tasker(ts: str, kind: str, tid: int = 7, entry: str = "TaskA", px: str = "Px1") -> str:
    return _line(
        ts,
        f'!!!OnEventNotify!!! [handle=true] [msg=Tasker.Task.{kind}] '
        f'[details={{"entry":"{entry}","task_id":{tid}}}]',
        px,
    )


def _node_event(ts: str, kind: str = "Succeeded", tid: int = 7, px: str = "Px1") -> str:
    return _line(
        ts,
        f'!!!OnEventNotify!!! [handle=true] [msg=Node.PipelineNode.{kind}] '
        f'[details={{"name":"N","node_id":1,"task_id":{tid}}}]',
        px,
    )


def test_scan_tasks_reads_event_bus_only_log(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _tasker("2026-12-25 10:00:00.000", "Starting")
        + _node_event("2026-12-25 10:00:01.000")
        + _node_event("2026-12-25 10:00:02.000", "Failed")
        + _tasker("2026-12-25 10:00:03.000", "Succeeded"),
        encoding="utf-8",
    )

    refs = scan_tasks(str(log))

    assert len(refs) == 1
    ref = refs[0]
    assert (ref.px, ref.task_id, ref.instance) == ("Px1", 7, 1)
    assert ref.entry == "TaskA"
    assert ref.steps == 2
    assert ref.first_ts == datetime(2026, 12, 25, 10, 0, 0)
    assert ref.end_ts == datetime(2026, 12, 25, 10, 0, 3)
    assert ref.ret is True


def test_scan_tasks_merges_dual_channels_without_double_count(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _start("2026-12-25 10:00:00.000")
        + _tasker("2026-12-25 10:00:00.001", "Starting")
        + _done("2026-12-25 10:00:00.500")
        + _node_event("2026-12-25 10:00:00.501")
        + _end("2026-12-25 10:00:01.000")
        + _tasker("2026-12-25 10:00:01.000", "Succeeded"),
        encoding="utf-8",
    )

    refs = scan_tasks(str(log))

    assert len(refs) == 1
    assert refs[0].steps == 1
    assert refs[0].ret is True
    assert refs[0].entry == "TaskA"
    assert refs[0].end_ts == datetime(2026, 12, 25, 10, 0, 1)


def test_scan_tasks_splits_reused_task_id_in_same_process(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _start("2026-12-25 10:00:00.000")
        + _done("2026-12-25 10:00:00.500")
        + _end("2026-12-25 10:00:01.000")
        + _start("2026-12-25 12:00:00.000")
        + _done("2026-12-25 12:00:01.000")
        + _tasker("2026-12-25 12:00:02.000", "Failed"),
        encoding="utf-8",
    )

    refs = scan_tasks(str(log))

    assert [(ref.instance, ref.steps) for ref in refs] == [(1, 1), (2, 1)]
    assert refs[0].first_ts == datetime(2026, 12, 25, 10, 0, 0)
    assert refs[0].ret is True
    assert refs[1].first_ts == datetime(2026, 12, 25, 12, 0, 0)
    assert refs[1].ret is None
    assert refs[1].failure == "Tasker 报告失败"


def test_scan_tasks_splits_reused_task_id_in_event_bus_only_log(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _tasker("2026-12-25 10:00:00.000", "Starting")
        + _node_event("2026-12-25 10:00:01.000")
        + _tasker("2026-12-25 10:00:02.000", "Succeeded")
        + _tasker("2026-12-25 12:00:00.000", "Starting")
        + _node_event("2026-12-25 12:00:01.000")
        + _tasker("2026-12-25 12:00:02.000", "Succeeded"),
        encoding="utf-8",
    )

    refs = scan_tasks(str(log))

    assert [ref.instance for ref in refs] == [1, 2]
    assert [ref.steps for ref in refs] == [1, 1]
    assert [ref.first_ts for ref in refs] == [
        datetime(2026, 12, 25, 10, 0, 0),
        datetime(2026, 12, 25, 12, 0, 0),
    ]


def test_scan_tasks_keeps_back_to_back_instances_separate(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _start("2026-12-25 10:00:00.000")
        + _done("2026-12-25 10:00:00.100")
        + _end("2026-12-25 10:00:00.200")
        + _start("2026-12-25 10:00:00.500")
        + _done("2026-12-25 10:00:00.600")
        + _end("2026-12-25 10:00:00.700"),
        encoding="utf-8",
    )

    refs = scan_tasks(str(log))

    assert [(ref.instance, ref.ret) for ref in refs] == [(1, True), (2, True)]


def test_flow_list_tasks_shows_instance_column(tmp_path: Path, capsys) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _start("2026-12-25 10:00:00.000")
        + _done("2026-12-25 10:00:00.500")
        + _start("2026-12-25 12:00:00.000")
        + _done("2026-12-25 12:00:01.000"),
        encoding="utf-8",
    )

    code = flow_cli.main([str(log), "--list-tasks", "--log-file", "none"])
    rows = [line for line in capsys.readouterr().out.splitlines() if line.startswith("Px")]

    assert code == 0
    assert len(rows) == 2
    assert [row.split()[2] for row in rows] == ["1", "2"]


def test_instance_window_ends_only_at_next_same_task_instance() -> None:
    a = TaskRef("Px1", 7, first_ts=datetime(2026, 12, 25, 10), instance=1)
    other = TaskRef("Px1", 8, first_ts=datetime(2026, 12, 25, 11), instance=1)
    b = TaskRef("Px1", 7, first_ts=datetime(2026, 12, 25, 12), instance=2)

    assert instance_window(a, [a, other, b]) == datetime(2026, 12, 25, 12) - timedelta(
        microseconds=1
    )
    assert instance_window(b, [a, other, b]) is None
    assert instance_window(other, [a, other, b]) is None


def test_latest_collects_reused_task_id_as_two_candidates(tmp_path: Path) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _start("2026-12-25 10:00:00.000")
        + _done("2026-12-25 10:00:00.500")
        + _end("2026-12-25 10:00:01.000")
        + _start("2026-12-25 12:00:00.000")
        + _done("2026-12-25 12:00:01.000")
        + _end("2026-12-25 12:00:02.000"),
        encoding="utf-8",
    )

    candidates = collect_candidates([str(log)], days=0)

    assert [candidate.task.instance for candidate in candidates] == [1, 2]
