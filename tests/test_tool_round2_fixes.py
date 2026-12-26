"""第二轮工具审计发现的回归：任务清单、pipeline 递归、趋势真实任务、task 窗口与参数摘要。"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from tools._pipeline_state import node_definitions, pipeline_modules
from tools.drawing.lib.flowlog.layout import task_span
from tools.drawing.lib.flowlog.render import FlowOptions
from tools.logs.lib.inspect import main as inspect_main
from tools.sentry.lib.task_trend_report import build_trend_rows
from tools.validation.lib import check_python


def _line(ts: str, message: str) -> str:
    return f"[{ts}][INF][Px1][Tx1][Utils/EventDispatcher.hpp][L65][MaaNS::EventDispatcher::notify] {message}\n"


def test_check_python_ignores_module_file_depth(tmp_path: Path, monkeypatch) -> None:
    """`Path(module.__file__).parents[N]` 的深度属于 module，不属于当前文件。"""
    monkeypatch.setattr(check_python, "REPO_ROOT", tmp_path)
    path = tmp_path / "tests" / "sample.py"
    path.parent.mkdir()
    path.write_text(
        "from pathlib import Path\n"
        "import tools.ci.setup_python_runtime as setup_python_runtime\n"
        "repo_root = Path(setup_python_runtime.__file__).resolve().parents[2]\n",
        encoding="utf-8",
    )
    report = check_python.Report()
    check_python.check_repo_root_depth([path], report)
    assert report.errors == []


def test_logs_tasks_reads_tasker_event_bus(tmp_path: Path, capsys) -> None:
    log = tmp_path / "maafw.log"
    log.write_text(
        _line(
            "2026-12-25 10:00:00.000",
            '!!!OnEventNotify!!! [handle=true] [msg=Tasker.Task.Starting] '
            '[details={"entry":"TaskGift","task_id":7}]',
        )
        + _line(
            "2026-12-25 10:01:00.000",
            '!!!OnEventNotify!!! [handle=true] [msg=Tasker.Task.Succeeded] '
            '[details={"entry":"TaskGift","task_id":7}]',
        ),
        encoding="utf-8",
    )

    assert inspect_main([str(log), "--view", "tasks"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 1
    assert payload["items"][0]["entry"] == "TaskGift"
    assert payload["items"][0]["framework_ret"] is True


def test_pipeline_state_walks_subdirectories(tmp_path: Path) -> None:
    root = tmp_path / "assets" / "resource" / "pipeline"
    (root / "battle").mkdir(parents=True)
    (root / "top.json").write_text('{"Top": {}}', encoding="utf-8")
    (root / "battle" / "auto.json").write_text('{"Sub": {}}', encoding="utf-8")

    assert pipeline_modules(tmp_path)["Sub"] == "battle/auto.json"
    assert node_definitions(tmp_path, None)["battle/auto.json"]["Sub"] == {}


def test_task_trend_keeps_known_task_without_ok() -> None:
    release = "MaaAshArms@v1.0.0-beta.38"
    rows, _ = build_trend_rows(
        [{"description": "Activity", "release": release, "_count": 12}],
        [
            {
                "description": "Activity",
                "release": release,
                "status": "internal_error",
                "_count": 12,
            }
        ],
        ["v1.0.0-beta.38"],
        known_task_names={"Activity"},
        min_latest_runs=1,
    )
    assert [row.task for row in rows] == ["Activity"]
    assert rows[0].version_rates["v1.0.0-beta.38"] == 1.0


def test_task_span_uses_same_px_end() -> None:
    start = datetime(2026, 1, 1, 10, 0, 0)
    parsed = SimpleNamespace(
        steps=[SimpleNamespace(ts=start, task_id=7)],
        task_ends=[
            (start + timedelta(minutes=1), "TaskA", 7, True, "Px1"),
            (start + timedelta(hours=2), "TaskA", 7, True, "Px2"),
        ],
        stats=SimpleNamespace(other_task_ts=[]),
        target_px="Px1",
    )
    assert task_span(parsed, 7) == (start, start + timedelta(minutes=1))


def test_flow_options_summary_includes_time_window() -> None:
    options = FlowOptions(t_from=datetime(2026, 1, 1, 10, 0, 0))
    assert options.summary()["t_from"] == "2026-01-01T10:00:00"
