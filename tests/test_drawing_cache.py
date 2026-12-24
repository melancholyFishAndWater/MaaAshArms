"""真实渲染 A → B → A，禁止靠重新画出一样的像素冒充命中。"""

import os
from pathlib import Path

import pytest

from tools.drawing.lib.flowlog import cli, paths, render
from tools.drawing.lib.flowlog.cache import lookup
from tools.drawing.lib.cases import runner
from tools.drawing.lib.cases.pack import load_case


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "flow"
    root.mkdir()
    for mod in (paths, cli, render):
        monkeypatch.setattr(mod, "DEFAULT_OUTDIR", str(root))
    for name in ("A", "B"):
        (tmp_path / f"{name}.log").write_text(
            "[2026-12-25 00:16:22.000][INF][Px1][Tx2][PipelineTask.cpp][L1][run_next] "
            'PipelineTask node done [result={"name":"'
            + name
            + '","completed":true,"action_id":1}] [task_id_=28]\n',
            encoding="utf-8",
        )
    return root


def _never(*args, **kwargs):
    pytest.fail("缓存命中不应该绘制像素")


def test_single_round_trip(folder, monkeypatch):
    def draw(name):
        assert (
            cli.main(
                [
                    str(folder.parent / f"{name}.log"),
                    "--outdir",
                    str(folder),
                    "--no-telemetry",
                    "--no-stale-check",
                    "--mermaid",
                ]
            )
            == 0
        )
        return next(folder.glob("*.png"))

    a = draw("A")
    stamp = a.stat().st_mtime_ns
    scene = folder / "images" / a.name
    scene.parent.mkdir(exist_ok=True)
    scene.write_bytes(b"scene")
    b = draw("B")
    assert not a.exists() and not scene.exists()
    cache = folder.parent / "flow-cache"
    cached = next(cache.glob("*/graph.png"))
    monkeypatch.setattr(render, "draw_flow", _never)
    assert draw("A") == a and not cached.exists() and not b.exists()
    assert a.stat().st_mtime_ns == stamp and a.with_suffix(".mmd").is_file()
    assert scene.read_bytes() == b"scene"
    assert draw("A") == a


def test_case_round_trip(folder, monkeypatch):
    manifest = {"cases": {}}

    def draw(name, **kwargs):
        return runner.run_case(
            load_case([str(folder.parent / f"{name}.log")]),
            render.FlowOptions(stale_check=False, **kwargs),
            outdir=str(folder),
            manifest=manifest,
            mermaid=True,
            force=False,
        )

    result = draw("A")
    png = Path(result.path)
    original = png.stat().st_mtime_ns
    paths.reconcile_outdir(folder, manifest=manifest)
    assert not png.exists() and not manifest["cases"]
    with monkeypatch.context() as m:
        m.setattr(render, "draw_flow", _never)
        assert draw("A") is None
    assert png.stat().st_mtime_ns == original and png.name in manifest["cases"]
    assert png.with_suffix(".mmd").is_file()
    paths.reconcile_outdir(folder, manifest=manifest)
    assert draw("A", scale=1.1) is not None


def test_cache_failure_keeps_drawing(folder):
    (folder.parent / "flow-cache").write_bytes(b"not a directory")
    png = folder / "old.png"
    png.write_bytes(b"old")
    paths.reconcile_outdir(folder)
    assert png.read_bytes() == b"old"
    assert lookup(str(folder), "x", False) is None


def test_no_cache_for_custom_dir(folder):
    custom = folder.parent / "custom"
    custom.mkdir()
    assert lookup(os.fspath(custom), "x", False) is None
    assert not (folder.parent / "flow-cache").exists()
