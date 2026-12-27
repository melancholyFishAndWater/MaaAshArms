"""白板图片转换只能扫描 vault root 内的目录。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PIL import Image

from tools.drawing.lib import whiteboard_images


def _run(monkeypatch, args: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["whiteboard", *args])
    return whiteboard_images.main()


@pytest.mark.parametrize("escape", ["relative-parent", "absolute-outside"])
@pytest.mark.parametrize("dry_run", [False, True])
def test_rejects_scan_dir_outside_root_without_changes(
    tmp_path, monkeypatch, capsys, escape, dry_run
):
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path if escape == "relative-parent" else tmp_path / "outside"
    outside.mkdir(exist_ok=True)
    image = outside / "board.jpg"
    Image.new("RGB", (4, 4), (20, 40, 60)).save(image, "JPEG")
    page = outside / "page.md"
    page.write_bytes("![](board.jpg)\n".encode())
    before_image = image.read_bytes()
    before_mtime = image.stat().st_mtime_ns
    before_page = page.read_bytes()

    scan_arg = ".." if escape == "relative-parent" else str(outside)
    args = ["--root", str(vault), "--dir", scan_arg]
    if dry_run:
        args.append("--dry-run")
    assert _run(monkeypatch, args) == 2
    assert "vault root" in capsys.readouterr().err
    assert image.read_bytes() == before_image
    assert image.stat().st_mtime_ns == before_mtime
    assert page.read_bytes() == before_page
    assert not (outside / "board.png").exists()


def test_converts_inside_root_and_rewrites_references(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    board = vault / "docs" / "白板"
    board.mkdir(parents=True)
    image = board / "cover.jpg"
    Image.new("RGB", (4, 4), (20, 40, 60)).save(image, "JPEG")
    page = board / "page.md"
    page.write_bytes("![](cover.jpg)\n".encode())

    assert _run(monkeypatch, ["--root", str(vault), "--dir", "docs/白板"]) == 0
    assert (board / "cover.png").is_file()
    assert not image.exists()
    assert page.read_text(encoding="utf-8") == "![](cover.png)\n"
