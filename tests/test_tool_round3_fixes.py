"""第三轮 tools/ 审计修复的回归：H1–H4 与若干高风险 M。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from tools._pipeline_state import strip_jsonc
from tools.drawing.lib.flowlog.logparse import parse_log
from tools.logs.lib.inspect import main as inspect_main

REPO_ROOT = Path(__file__).resolve().parents[1]


def native(ts: str, msg: str, px: str = "Px1") -> str:
    return (
        f"[{ts}][INF][{px}][Tx1][Event.cpp][L1][notify] {msg}\n"
    )


def tasker(ts: str, kind: str, tid: int = 7, px: str = "Px1", entry: str = "TaskA") -> str:
    return native(
        ts,
        f"!!!OnEventNotify!!! [handle=true] [msg=Tasker.Task.{kind}] "
        f'[details={{"entry":"{entry}","task_id":{tid}}}]',
        px,
    )


def node_done(ts: str, tid: int = 7, px: str = "Px1", name: str = "NodeA") -> str:
    return (
        f"[{ts}][INF][{px}][Tx1][PipelineTask.cpp][L1][run] "
        f'PipelineTask node done [result={{"name":"{name}","completed":true}}] '
        f"[task_id_={tid}]\n"
    )


def test_whiteboard_default_root_is_repo_root() -> None:
    from tools.drawing.lib import whiteboard_images

    assert Path(whiteboard_images.__file__).resolve().parents[3] == REPO_ROOT


def test_parse_log_ignores_foreign_px_failed_and_timeout() -> None:
    text = node_done("2026-01-01 10:00:00.000") + tasker(
        "2026-01-01 12:00:00.000", "Failed", px="Px2"
    )
    parsed = parse_log(text, None, None, 7, False, px="Px1")
    assert parsed.span is not None and parsed.span[1] == datetime.max
    assert parsed.events == []

    timed = node_done("2026-01-01 10:00:00.000") + native(
        "2026-01-01 12:00:00.000", "Task timeout [pretask.name=OtherNode]", "Px2"
    )
    parsed = parse_log(timed, None, None, 7, False, px="Px1")
    assert not any("识别超时" in event.name for event in parsed.events)


def test_parse_log_terminal_failure_box_needs_same_task_and_px() -> None:
    text = (
        node_done("2026-01-01 10:00:00.000")
        + native(
            "2026-01-01 10:00:01.000",
            '[msg=Node.PipelineNode.Failed] [details={"name":"NodeA","task_id":null}]',
        )
        + tasker("2026-01-01 10:00:02.000", "Failed", tid=8)
    )
    parsed = parse_log(text, None, None, 7, False, px="Px1")
    assert not any("节点失败" in event.name for event in parsed.events)


def test_inspect_tasks_merges_dual_channels_and_splits_reused_task(
    tmp_path: Path, capsys
) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        native("2026-12-25 10:00:00.000", 'task start: [cb_detail={"entry":"TaskA","task_id":7}]')
        + tasker("2026-12-25 10:00:00.001", "Starting")
        + node_done("2026-12-25 10:00:00.500", 7)
        + native("2026-12-25 10:00:01.000", 'task end: [cb_detail={"entry":"TaskA","task_id":7}] [ret=true]')
        + tasker("2026-12-25 10:00:01.000", "Succeeded")
        + native("2026-12-25 12:00:00.000", 'task start: [cb_detail={"entry":"TaskA","task_id":7}]')
        + native("2026-12-25 12:00:02.000", 'task end: [cb_detail={"entry":"TaskA","task_id":7}] [ret=false]')
        + tasker("2026-12-25 12:00:02.000", "Failed"),
        encoding="utf-8",
    )
    assert inspect_main([str(log), "--view", "tasks"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["warnings"] == []
    assert payload["total"] == 2
    assert [item["framework_ret"] for item in payload["items"]] == [True, False]
    assert payload["items"][0]["end"] == "2026-12-25T10:00:01.000"
    assert payload["items"][1]["start"] == "2026-12-25T12:00:00.000"
    assert payload["items"][0]["node_done_count"] == 1


def test_inspect_node_done_count_reads_event_bus(tmp_path: Path, capsys) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        tasker("2026-12-25 10:00:00.000", "Starting")
        + native(
            "2026-12-25 10:00:01.000",
            '!!!OnEventNotify!!! [handle=true] [msg=Node.PipelineNode.Succeeded] '
            '[details={"name":"N","node_id":1,"task_id":7}]',
        )
        + native(
            "2026-12-25 10:00:02.000",
            '!!!OnEventNotify!!! [handle=true] [msg=Node.PipelineNode.Failed] '
            '[details={"name":"N","node_id":1,"task_id":7}]',
        ),
        encoding="utf-8",
    )
    assert inspect_main([str(log), "--view", "tasks"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["items"][0]["node_done_count"] == 2


def test_cleanup_temp_rejects_root_outside_temp(monkeypatch, capsys) -> None:
    from tools.cleanup import cli

    assert cli.main(["temp", "--root", str(REPO_ROOT / "assets"), "--days", "1", "--dry-run"]) == 2
    assert "allow-any-root" in capsys.readouterr().out


def test_setup_python_runtime_guard_rejects_repo_meta(tmp_path: Path) -> None:
    from tools.ci import setup_python_runtime

    for name in (".git", "scripts", ".agents"):
        with pytest.raises(setup_python_runtime.SetupError):
            setup_python_runtime.guard_dest(REPO_ROOT / name)


def test_version_key_does_not_equate_prerelease_with_final() -> None:
    from tools.ci.setup_python_runtime import _version_key

    assert _version_key("5.15.0rc0") != _version_key("5.15.0")
    assert _version_key("5.15.0rc0") < _version_key("5.15.0")


def test_strip_jsonc_keeps_strings_with_trailing_comma_like_text() -> None:
    text = '{"x":"a,}","y":[1,]}'
    assert json.loads(strip_jsonc(text)) == {"x": "a,}", "y": [1]}


def test_perf_output_guard_rejects_debug_and_pipeline_and_input_dir() -> None:
    from tools.perf.lib.output_guard import output_error

    assert output_error("D:/MaaAshArms/debug/out.json", []) is not None
    assert output_error(str(REPO_ROOT / "assets" / "resource" / "pipeline" / "x.json"), []) is not None
    assert output_error(
        str(REPO_ROOT / "temp" / "perf" / "out.json"),
        [REPO_ROOT / "temp" / "perf" / "maafw.log"],
    ) is not None
    assert output_error(str(REPO_ROOT / "temp" / "perf" / "out.json"), []) is None


def test_extract_candidates_keeps_same_node_from_different_times() -> None:
    from tools.sentry.lib.telemetry_candidates import extract_candidates

    text = (
        '[2026-11-03 08:00:00.000][INF][Px1][Tx1][Event.cpp][L1][notify] '
        '[msg=Node.PipelineNode.Failed] [details={"name":"BaseTaskStopError","node_id":1,"task_id":7}]\n'
        '[2026-11-03 20:00:00.000][INF][Px1][Tx1][Event.cpp][L1][notify] '
        '[msg=Node.PipelineNode.Failed] [details={"name":"BaseTaskStopError","node_id":1,"task_id":7}]\n'
    )
    candidates = extract_candidates(text)
    assert [c.ts.hour for c in candidates] == [8, 20]


def test_speed_report_trims_empty_tasks_and_reports_unparseable_release() -> None:
    from tools.sentry.lib.speed_report import build_speed_report

    def row(task: str, release: str, p50: float) -> dict:
        return {
            "description": task,
            "release": release,
            "_count": 5,
            "execution_class": "completed",
            "p50(span_duration)": p50,
            "p95(span_duration)": p50,
            "avg(span_duration)": p50,
        }

    report = build_speed_report(
        [
            row("OldOnly", "MaaAshArms@v1.0.0-beta.1", 10.0),
            row("New", "MaaAshArms@v1.0.0-beta.9", 10.0),
            row("New", "MaaAshArms@v1.0.0-beta.10", 11.0),
        ],
        last=2,
    )
    assert report.tasks == ("New",)
    assert report.versions == ("v1.0.0-beta.9", "v1.0.0-beta.10")

    bad = build_speed_report([row("Task", "other-client@v9.9.9", 1.0)])
    assert bad.tasks == ()
    assert "other-client@v9.9.9" in bad.skipped_versions


def test_v2_recognition_rules_read_param(tmp_path: Path) -> None:
    from tools.validation.lib.refs.model import Ctx, Node, recognition_parts
    from tools.validation.lib.refs.rules_pipeline_a import guard_probes
    from tools.validation.lib.refs.rules_pipeline_b import check_a29_and_box_index

    data = {"recognition": {"type": "And", "param": {"all_of": ["A", "B"]}}, "action": "Click"}
    assert recognition_parts(data) == ("And", {"all_of": ["A", "B"]})
    assert guard_probes(data) == {"A", "B"}
    ctx = Ctx(repo_root=REPO_ROOT)
    ctx.nodes["X"] = Node("X", data, tmp_path / "pipeline.json")
    check_a29_and_box_index(ctx)
    assert [finding.id for finding in ctx.findings] == ["A29-and-box-index"]
