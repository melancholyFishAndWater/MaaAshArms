"""绘图输出到默认目录 temp/flow 时，绘制前先尝试清空旧绘图产物。

约定覆盖 `flow` / `cases` / `latest`；显式指向别处的 `--out` / `--outdir`、
只读预览模式与 `--no-prune` 不清空。
"""
from datetime import datetime

import pytest

from tools.drawing.lib import latest as latest_cli
from tools.drawing.lib.cases import cli as cases_cli
from tools.drawing.lib.cases.pack import Case
from tools.drawing.lib.flowlog import cli as flow_cli
from tools.drawing.lib.flowlog import paths as drawing_paths
from tools.drawing.lib.flowlog.logparse import TaskRef


def test_flow_default_outdir_clears():
    args = flow_cli.create_argument_parser().parse_args(["fake.log"])
    assert flow_cli._uses_default_outdir(args)


def test_flow_explicit_out_does_not_clear():
    args = flow_cli.create_argument_parser().parse_args(["fake.log", "--out", "x.png"])
    assert not flow_cli._uses_default_outdir(args)


@pytest.mark.parametrize("argv", [["--telemetry-bulk"], ["--case", "fake.log"]])
def test_cases_default_outdir_clears(argv):
    args = cases_cli.create_argument_parser().parse_args(argv)
    assert cases_cli._clears_default_outdir(args)


def test_cases_custom_outdir_does_not_clear():
    args = cases_cli.create_argument_parser().parse_args(
        ["--telemetry-bulk", "--outdir", "temp/x"]
    )
    assert not cases_cli._clears_default_outdir(args)


def test_cases_no_prune_skips_default_clear():
    args = cases_cli.create_argument_parser().parse_args(
        ["--telemetry-bulk", "--no-prune"]
    )
    assert not cases_cli._clears_default_outdir(args)


@pytest.mark.parametrize("preview", ["--telemetry-only", "--list-cases"])
def test_cases_preview_does_not_clear(preview):
    args = cases_cli.create_argument_parser().parse_args(
        ["--case", "fake.log", preview]
    )
    assert not cases_cli._clears_default_outdir(args)


def test_cases_main_clears_default_outdir_before_drawing(monkeypatch, tmp_path):
    default = tmp_path / "flow"
    default.mkdir()
    (default / "old.png").write_bytes(b"x")
    (default / "keep.log").write_text("x", encoding="utf-8")
    monkeypatch.setattr(drawing_paths, "DEFAULT_OUTDIR", str(default))
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="fake", log_path="fake.log")
    )
    monkeypatch.setattr(cases_cli, "run_case", lambda *a, **k: None)
    monkeypatch.setattr(cases_cli, "_failure_event", lambda *a, **k: None)
    monkeypatch.setattr(
        cases_cli, "code_stages", lambda: {"parse_impl": "p", "raster_impl": "r"}
    )
    monkeypatch.setattr(cases_cli.release_mark, "fixed_issue_ids", lambda: ("", set()))
    assert (
        cases_cli.main(
            [
                "--case",
                "fake.log",
                "--no-telemetry",
                "--no-local-release",
                "--log-file",
                "none",
                "--outdir",
                str(default),
            ]
        )
        == 0
    )
    assert not (default / "old.png").exists()
    assert (default / "keep.log").exists()


def test_latest_main_clears_default_outdir_before_drawing(monkeypatch, tmp_path):
    default = tmp_path / "flow"
    default.mkdir()
    (default / "old.png").write_bytes(b"x")
    (default / "keep.log").write_text("x", encoding="utf-8")
    monkeypatch.setattr(drawing_paths, "DEFAULT_OUTDIR", str(default))
    monkeypatch.setattr(latest_cli, "discover_logs", lambda *a, **k: ["fake.log"])
    candidate = latest_cli.Candidate(
        log_path="fake.log",
        task=TaskRef(px="Px1", task_id=1, entry="TaskX", first_ts=datetime(2026, 1, 1)),
    )
    monkeypatch.setattr(latest_cli, "collect_candidates", lambda *a, **k: [candidate])
    drawn = []
    monkeypatch.setattr(
        latest_cli, "_draw_one", lambda *a, **k: drawn.append(a[0]) or True
    )
    assert latest_cli.main(["--outdir", str(default)]) == 0
    assert len(drawn) == 1
    assert not (default / "old.png").exists()
    assert (default / "keep.log").exists()


def test_latest_list_does_not_clear(monkeypatch, tmp_path):
    default = tmp_path / "flow"
    default.mkdir()
    (default / "old.png").write_bytes(b"x")
    monkeypatch.setattr(drawing_paths, "DEFAULT_OUTDIR", str(default))
    monkeypatch.setattr(latest_cli, "discover_logs", lambda *a, **k: ["fake.log"])
    candidate = latest_cli.Candidate(
        log_path="fake.log",
        task=TaskRef(px="Px1", task_id=1, entry="TaskX", first_ts=datetime(2026, 1, 1)),
    )
    monkeypatch.setattr(latest_cli, "collect_candidates", lambda *a, **k: [candidate])
    assert latest_cli.main(["--outdir", str(default), "--list"]) == 0
    assert (default / "old.png").exists()
