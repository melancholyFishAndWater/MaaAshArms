"""校验入口的路径错误回归：拼错输入不能静默 0，也不能抛原始 traceback。"""

import json
import sys

import pytest

from tools.validation.lib import check_python, validate_schema
from tools.validation.lib.refs import report as refs_report


def test_check_python_rejects_missing_root(capsys):
    assert check_python.main(["--root", "temp/tools-round2/does-not-exist"]) == 2
    assert "--root 无效" in capsys.readouterr().err


def test_check_python_reads_bom_and_coding_cookie(tmp_path):
    bom = tmp_path / "bom.py"
    bom.write_bytes(b"\xef\xbb\xbfprint('ok')\n")
    gbk = tmp_path / "gbk.py"
    gbk.write_bytes("# -*- coding: gbk -*-\nprint('中文')\n".encode("gbk"))
    assert "print('ok')" in check_python._read_python_source(bom)
    assert "中文" in check_python._read_python_source(gbk)


def test_validate_schema_rejects_missing_schema_dir(monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        ["validate_schema", "--schema-dir", "temp/tools-round2/does-not-exist"],
    )
    with pytest.raises(SystemExit) as exc:
        validate_schema.main()
    assert exc.value.code == 2
    assert "schema directory does not exist" in capsys.readouterr().err


def test_validate_refs_reports_missing_explicit_path(tmp_path, capsys):
    code = refs_report.main(
        ["--pipeline", str(tmp_path / "missing-pipeline"), "--format", "json"]
    )
    assert code == 1
    data = json.loads(capsys.readouterr().out)
    assert any(item["id"] == "A0-path-missing" for item in data["findings"])
