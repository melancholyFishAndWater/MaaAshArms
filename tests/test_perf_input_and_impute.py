"""tools/perf rounds 的日志输入与缺失节点补齐回归。"""
from __future__ import annotations

from pathlib import Path

from tools.perf.lib.rounds_lib.logs import Window
from tools.perf.lib.rounds_lib.scope import discover, impute_missing, mfa_log_files


def test_discover_expands_wildcard_directories(tmp_path: Path) -> None:
    debug = tmp_path / "debug"
    debug.mkdir()
    (debug / "maafw.log").write_text("", encoding="utf-8")
    (debug / "agent").mkdir()
    (debug / "agent" / "maafw.log").write_text("", encoding="utf-8")

    found, notes = discover([str(debug / "*")])

    assert found
    assert all(path.is_file() for path in found)
    assert debug / "maafw.log" in found
    assert notes == []


def test_mfa_log_dir_expands_log_files(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    wanted = logs / "log-20261218.log"
    wanted.write_text("", encoding="utf-8")
    (logs / "not-a-panel.log").write_text("", encoding="utf-8")

    assert mfa_log_files([logs]) == [wanted]


def test_impute_missing_ignores_framework_windows() -> None:
    real = Window("Real", 0, 0, 1000.0, 1000.0)
    framework = Window("@mse/action", 0, 0, 1.0, 1.0)
    missing = Window("Gone", 0, 0, 5000.0, 5000.0)

    average, count = impute_missing([real, framework, missing], {"Real": "real.json"})

    assert (average, count) == (1000.0, 1)
    assert missing.ms == 1000.0
    assert missing.raw_ms == 5000.0
    assert impute_missing([framework, missing], {}) == (None, 0)
