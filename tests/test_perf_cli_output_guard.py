"""perf 的 `none` 哨兵只用于 `--log-file`，不能放过产物或工作目录保护。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tools.perf.lib import bench
from tools.perf.lib.rounds_lib import cli as rounds_cli
from tools.perf.lib.waits_lib import cli as waits_cli

REPO_ROOT = Path(__file__).resolve().parents[1]


def _mini_log(tmp_path: Path) -> Path:
    path = tmp_path / "maafw.log"
    path.write_text(
        "[2026-12-27 10:00:00.000][INF][Px1][Tx1][PipelineTask.cpp][L1][run] hello\n",
        encoding="utf-8",
    )
    return path


def _record_guard_calls(monkeypatch, module) -> list[str]:
    calls: list[str] = []
    original = module.output_error

    def guarded(target: str, inputs: list[Path]) -> str | None:
        calls.append(target)
        return original(target, inputs)

    monkeypatch.setattr(module, "output_error", guarded)
    return calls


def _assert_blocked(monkeypatch, module, tmp_path, invoke) -> list[str]:
    calls = _record_guard_calls(monkeypatch, module)
    monkeypatch.chdir(REPO_ROOT)
    stray = REPO_ROOT / "none"
    existed = stray.exists()
    before = stray.read_bytes() if stray.is_file() else None
    try:
        code = invoke()
    finally:
        if not existed and stray.is_dir():
            shutil.rmtree(stray)
        elif not existed and stray.exists():
            stray.unlink()
    assert code == 2
    assert "none" in calls
    if existed:
        assert stray.read_bytes() == before
    else:
        assert not stray.exists()
    return calls


@pytest.mark.parametrize("option", ["--json", "--md", "--csv"])
def test_waits_output_none_is_protected(monkeypatch, tmp_path, option):
    log = _mini_log(tmp_path)
    _assert_blocked(
        monkeypatch,
        waits_cli,
        tmp_path,
        lambda: waits_cli.main(["--logs", str(log), option, "none"]),
    )


def test_rounds_json_none_is_protected(monkeypatch, tmp_path):
    log = _mini_log(tmp_path)
    _assert_blocked(
        monkeypatch,
        rounds_cli,
        tmp_path,
        lambda: rounds_cli.main([str(log), "--no-pipeline", "--json", "none"]),
    )


def test_bench_work_dir_none_is_protected(monkeypatch, tmp_path):
    def stop_before_heavy_work(_modes):
        raise AssertionError("bench 应已在产物路径保护处返回")

    monkeypatch.setattr(bench, "expand_modes", stop_before_heavy_work)
    _assert_blocked(
        monkeypatch,
        bench,
        tmp_path,
        lambda: bench.main(["--work-dir", "none"]),
    )


@pytest.mark.parametrize("which", ["rounds", "waits"])
def test_log_file_none_stays_silent(monkeypatch, tmp_path, which):
    log = _mini_log(tmp_path)
    module = rounds_cli if which == "rounds" else waits_cli
    calls = _record_guard_calls(monkeypatch, module)
    monkeypatch.chdir(REPO_ROOT)
    if which == "rounds":
        code = rounds_cli.main([str(log), "--no-pipeline", "--log-file", "none"])
    else:
        code = waits_cli.main(["--logs", str(log), "--log-file", "none"])
    assert code == 0
    assert calls == []
