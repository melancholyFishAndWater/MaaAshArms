"""tools/cleanup 在忽略文件不可读时必须中止，不能把保护项当默认全删。"""
from __future__ import annotations

from pathlib import Path

import pytest

from tools.cleanup import cli


def test_unreadable_cleanupignore_aborts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "temp"
    root.mkdir()
    (root / ".cleanupignore").write_text("keep.txt\n", encoding="utf-8")
    keep = root / "keep.txt"
    keep.write_text("keep", encoding="utf-8")

    original = Path.read_text

    def fake_read_text(self: Path, *args, **kwargs):
        if self.name == ".cleanupignore":
            raise PermissionError("locked")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fake_read_text)

    code = cli.main(["temp", "--root", str(root), "--allow-any-root"])

    assert code == 2
    assert keep.exists()
    assert "读取失败" in capsys.readouterr().out
