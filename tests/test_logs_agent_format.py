"""tools/logs 对 agent.log 与捕获等级的回归。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tools.logs.lib.inspect import main as inspect_main


def test_agent_file_header_is_parsed() -> None:
    from tools.logs.lib.headers import parse_header

    header = parse_header("2026-12-14 16:07:01,944 | ERROR    | maasharms:ferror:131 | boom")
    assert header.format == "agent_file"
    assert header.level == "ERROR"
    assert header.ts is not None and header.ts.microsecond == 944000
    assert header.pid is None and header.client is None


def test_agent_capture_levels_and_level_filter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = tmp_path / "agent.log"
    log.write_text(
        "2026-12-14 16:07:01,944 | WARNING  | maasharms:test:1 | warn\n"
        "2026-12-14 16:07:02,944 | ERROR    | maasharms:test:2 | err\n",
        encoding="utf-8",
    )

    assert inspect_main([str(log), "--view", "search", "--level", "ERROR"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 1
    assert payload["items"][0]["level"] == "ERROR"


def test_inspect_rejects_abbreviated_options(tmp_path: Path) -> None:
    log = tmp_path / "agent.log"
    log.write_text("2026-12-14 16:07:01,944 | INFO | x | ok\n", encoding="utf-8")

    old = sys.argv
    sys.argv = ["tools/logs/cli.py", str(log), "--view", "tasks", "--le", "ERR"]
    try:
        with pytest.raises(SystemExit) as exc:
            inspect_main()
        assert exc.value.code == 2
    finally:
        sys.argv = old
