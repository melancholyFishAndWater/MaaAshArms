"""validate-schema 在 default schema 缺失时不能静默放行 default_pipeline.json。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tools.validation.lib import validate_schema


def test_missing_default_schema_is_an_error_when_default_file_exists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = tmp_path / "resource"
    resource.mkdir()
    (resource / "default_pipeline.json").write_text("{}", encoding="utf-8")
    missing_schema = tmp_path / "missing.schema.json"

    argv = [
        "validate-schema",
        "--schema-dir", "deps/tools",
        "--resource-dirs", str(resource),
        "--exclude-dirs",
        "--interface-files", "assets/interface.json",
        "--task-dirs", "assets/resource/tasks",
        "--default-pipeline-schema", str(missing_schema),
    ]
    monkeypatch.setattr(sys, "argv", argv)

    with pytest.raises(SystemExit) as exc:
        validate_schema.main()

    assert exc.value.code == 1
    output = capsys.readouterr()
    combined = output.out + output.err
    assert "cannot validate" in combined
    assert "All validations passed" not in combined
