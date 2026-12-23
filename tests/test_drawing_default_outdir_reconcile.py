"""默认输出目录 `temp/flow`：画完后按本轮对账清理，其余全删（2026-12-23 口径）。

覆盖：

* `should_reconcile_default_outdir` / `is_default_outdir` 判定，只读预览、`--no-prune`、
  自定义 `--outdir` 不清理；
* `reconcile_outdir`：keep_files / keep_images / keep_stems / keep_paths / manifest、
  未知文件与子目录递归删除、只读文件与链接安全、`manifest=None` 删 `manifest.json`；
* `flow` / `cases`（单包与批量）/ `latest` 默认目录端到端：保留本轮产物、输入、
  manifest 与相关现场图，删旧产物与未知文件；失败保护、空 cards 安全、`--clean-flow`
  仍显式整清、自定义目录不清。

所有用例都在 `tmp_path` 上，并把 `paths.DEFAULT_OUTDIR` 及调用方模块里的默认目录一起
monkeypatch 进 tmp；不触碰真实 `temp/flow`。
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.drawing.lib import latest as latest_cli
from tools.drawing.lib.cases import cli as cases_cli
from tools.drawing.lib.cases import overview as cases_overview
from tools.drawing.lib.cases.pack import Case, log_digest
from tools.drawing.lib.flow_from_log import FlowResult, MediaEntry
from tools.drawing.lib.flowlog import cli as flow_cli
from tools.drawing.lib.flowlog import paths as drawing_paths
from tools.drawing.lib.flowlog.logparse import TaskRef


@pytest.fixture
def default_outdir(tmp_path, monkeypatch):
    """把默认产出目录指到 tmp 下的 flow/，并同步各调用方模块里按值导入的常量。"""
    default = tmp_path / "flow"
    default.mkdir()
    monkeypatch.setattr(drawing_paths, "DEFAULT_OUTDIR", str(default))
    monkeypatch.setattr(cases_cli, "DEFAULT_OUTDIR", str(default))
    monkeypatch.setattr(flow_cli, "DEFAULT_OUTDIR", str(default))
    monkeypatch.setattr(latest_cli, "DEFAULT_OUTDIR", str(default))
    return default


def _candidate(log_path: Path) -> latest_cli.Candidate:
    return latest_cli.Candidate(
        log_path=str(log_path),
        task=TaskRef(
            px="Px1",
            task_id=7,
            entry="TaskX",
            first_ts=datetime(2026, 1, 1, 9, 0, 0),
        ),
    )


def _write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _patch_cases_common(monkeypatch) -> None:
    """cases 的公共打桩：不碰遥测/本地 release/证据目录/工具日志。"""
    monkeypatch.setattr(cases_cli, "set_evidence_dirs", lambda *a, **k: None)
    monkeypatch.setattr(
        cases_cli, "code_stages", lambda: {"parse_impl": "p", "raster_impl": "r"}
    )
    monkeypatch.setattr(cases_cli.release_mark, "fixed_issue_ids", lambda: ("", set()))


def _fake_run_case(
    *,
    name: str,
    mmd: bool = False,
    failure: bool = False,
    calls: dict | None = None,
):
    """替身 `run_case`：写 png/mmd、记 manifest、收 kept；不依赖 Pillow。"""

    def run(case, options, *, outdir, mermaid, force, manifest, origin="case", kept=None, **kwargs):
        if calls is not None:
            calls["kept"] = kept
            calls["origin"] = origin
        if failure:
            raise ValueError("render failed")
        path = os.path.join(outdir, name)
        Path(path).write_bytes(b"png")
        sidecar = None
        if mermaid:
            sidecar = os.path.splitext(path)[0] + ".mmd"
            Path(sidecar).write_text("graph TD\n", encoding="utf-8")
        manifest.setdefault("cases", {})[name] = {
            "fingerprint": {
                "log": log_digest(case),
                "options": options.summary(),
                "source": case.describe(),
            },
            "issue": options.issue or "",
            "origin": origin,
            "mermaid": sidecar,
        }
        if kept is not None:
            kept.add(name)
        return FlowResult(
            path=path,
            mermaid=sidecar,
            width=10,
            height=10,
            steps=1,
            boxes=1,
            rounds=1,
        )

    return run


# --------------------------------------------------------------------------- #
# 判定与开关
# --------------------------------------------------------------------------- #


def test_should_reconcile_default_outdir(default_outdir, tmp_path):
    assert drawing_paths.should_reconcile_default_outdir(None) is True
    assert drawing_paths.should_reconcile_default_outdir(str(default_outdir)) is True
    assert drawing_paths.is_default_outdir(drawing_paths.DEFAULT_OUTDIR) is True
    assert drawing_paths.is_default_outdir(str(tmp_path / "flow" / "sub")) is False
    assert drawing_paths.should_reconcile_default_outdir(str(tmp_path / "elsewhere")) is False
    assert (
        drawing_paths.should_reconcile_default_outdir(
            str(default_outdir), keep_old=True
        )
        is False
    )


def test_flow_uses_default_outdir_detection(default_outdir):
    parser = flow_cli.create_argument_parser()
    assert flow_cli._uses_default_outdir(parser.parse_args(["fake.log"]))
    assert flow_cli._uses_default_outdir(
        parser.parse_args(["fake.log", "--outdir", str(default_outdir)])
    )
    assert not flow_cli._uses_default_outdir(
        parser.parse_args(["fake.log", "--out", "x.png"])
    )
    assert not flow_cli._uses_default_outdir(
        parser.parse_args(["fake.log", "--outdir", str(default_outdir.parent / "x")])
    )


@pytest.mark.parametrize("argv", [["--telemetry-bulk"], ["--case", "fake.log"]])
def test_cases_default_outdir_reconciles(argv, default_outdir):
    args = cases_cli.create_argument_parser().parse_args(argv)
    assert cases_cli._reconciles_default_outdir(args)


def test_cases_custom_outdir_does_not_reconcile(tmp_path, default_outdir):
    args = cases_cli.create_argument_parser().parse_args(
        ["--telemetry-bulk", "--outdir", str(tmp_path / "custom")]
    )
    assert not cases_cli._reconciles_default_outdir(args)


def test_cases_no_prune_skips_reconcile(default_outdir):
    args = cases_cli.create_argument_parser().parse_args(
        ["--telemetry-bulk", "--no-prune"]
    )
    assert not cases_cli._reconciles_default_outdir(args)


@pytest.mark.parametrize("preview", ["--telemetry-only", "--list-cases"])
def test_cases_preview_does_not_reconcile(preview, default_outdir):
    args = cases_cli.create_argument_parser().parse_args(
        ["--case", "fake.log", preview]
    )
    assert not cases_cli._reconciles_default_outdir(args)


# --------------------------------------------------------------------------- #
# reconcile_outdir 本身
# --------------------------------------------------------------------------- #


def test_reconcile_keeps_current_round_and_removes_rest(default_outdir):
    root = default_outdir
    _write(root / "keep.png")
    _write(root / "keep.mmd", b"graph TD")
    _write(root / "old.png")
    _write(root / "old.mmd", b"graph TD")
    _write(root / "unused.log")
    _write(root / "input.log")
    _write(root / "junk" / "deep" / "x.txt")
    _write(root / "images" / "keep_1.png")
    _write(root / "images" / "keep-2.png")
    _write(root / "images" / "old.png")
    _write(root / "images" / "stray.txt")
    manifest = {
        "schema": 2,
        "cases": {
            "keep.png": {"issue": "PYTHON-K", "mermaid": str(root / "keep.mmd")},
            "old.png": {"issue": "PYTHON-OLD"},
            "missing.png": {"issue": "PYTHON-M"},
        },
        "images": {
            "keep_1.png": {"issue": "PYTHON-K"},
            "old.png": {"issue": "PYTHON-OLD"},
            "missing.png": {"issue": "PYTHON-M"},
        },
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    cleaned = drawing_paths.reconcile_outdir(
        root,
        keep_files={"keep.png", "keep.mmd"},
        keep_images={"keep_1.png"},
        keep_stems={"keep"},
        keep_paths=[root / "input.log"],
        manifest=manifest,
    )

    # 删掉：old.png/old.mmd/unused.log/junk/deep/x.txt/images/old.png/images/stray.txt = 6 文件，
    # junk/deep/junk = 2 目录；images 还有保留图所以留着。
    assert (cleaned.files, cleaned.dirs) == (6, 2)
    for name in ("keep.png", "keep.mmd", "input.log", "manifest.json"):
        assert (root / name).is_file(), name
    for name in ("old.png", "old.mmd", "unused.log"):
        assert not (root / name).exists(), name
    assert not (root / "junk").exists()
    for name in ("keep_1.png", "keep-2.png"):
        assert (root / "images" / name).is_file(), name
    for name in ("old.png", "stray.txt"):
        assert not (root / "images" / name).exists(), name
    assert "old.png" not in manifest["cases"]
    assert "missing.png" not in manifest["cases"]
    assert "keep.png" in manifest["cases"]
    assert "old.png" not in manifest["images"]
    assert "missing.png" not in manifest["images"]
    assert "keep_1.png" in manifest["images"]


def test_reconcile_manifest_none_removes_manifest_json(default_outdir):
    root = default_outdir
    _write(root / "keep.png")
    _write(root / "manifest.json", b"{}")
    _write(root / "images" / "old.png")
    _write(root / "input.log")
    cleaned = drawing_paths.reconcile_outdir(
        root,
        keep_files={"keep.png"},
        keep_paths=[root / "input.log"],
        manifest=None,
    )
    assert (cleaned.files, cleaned.dirs) == (2, 1)
    assert not (root / "manifest.json").exists()
    assert not (root / "images").exists()
    assert (root / "keep.png").is_file()
    assert (root / "input.log").is_file()


def test_reconcile_protects_input_directory_tree_and_ignores_outside(
    default_outdir, tmp_path
):
    root = default_outdir
    _write(root / "cases" / "debug" / "maafw.log")
    _write(root / "cases" / "debug" / "vision" / "a.jpg")
    _write(root / "cases" / "old.png")
    _write(root / "outside-input.log")
    _write(root / "other" / "old.png")
    outside = _write(tmp_path / "elsewhere" / "input.log")
    cleaned = drawing_paths.reconcile_outdir(
        root,
        keep_files=(),
        keep_paths=[root / "cases" / "debug" / "maafw.log", outside],
        manifest=None,
    )
    # `cases` 顶层整棵保留（输入所在目录）；`other` 不是输入所在顶层 → 删
    assert (root / "cases" / "debug" / "maafw.log").is_file()
    assert (root / "cases" / "debug" / "vision" / "a.jpg").is_file()
    assert (root / "cases" / "old.png").is_file()
    assert not (root / "outside-input.log").exists()
    assert not (root / "other").exists()
    assert outside.is_file()
    assert (cleaned.files, cleaned.dirs) == (2, 1)


def test_reconcile_skips_entirely_when_input_is_outdir_or_ancestor(default_outdir):
    root = default_outdir
    old = _write(root / "old.png")
    scene = _write(root / "images" / "old.png")
    _write(root / "manifest.json", b"{}")
    same = drawing_paths.reconcile_outdir(
        root, keep_files=(), keep_paths=[root], manifest=None
    )
    assert (same.files, same.dirs) == (0, 0)
    assert old.is_file() and scene.is_file() and (root / "manifest.json").is_file()
    ancestor = drawing_paths.reconcile_outdir(
        root, keep_files=(), keep_paths=[root.parent], manifest=None
    )
    assert (ancestor.files, ancestor.dirs) == (0, 0)
    assert old.is_file() and scene.is_file() and (root / "manifest.json").is_file()
    # keep_paths 传生成器也只消费一次；输入文件仍在时其余照常对账
    other = drawing_paths.reconcile_outdir(
        root,
        keep_files=(),
        keep_paths=(path for path in [root / "old.png"]),
        manifest=None,
    )
    assert (other.files, other.dirs) == (2, 1)
    assert old.is_file()
    assert not scene.exists()
    assert not (root / "manifest.json").exists()


def test_reconcile_removes_empty_images_and_unknown_dirs(default_outdir):
    root = default_outdir
    _write(root / "images" / "old.png")
    (root / "empty").mkdir()
    cleaned = drawing_paths.reconcile_outdir(root, keep_files=(), manifest=None)
    assert (cleaned.files, cleaned.dirs) == (1, 2)
    assert not (root / "images").exists()
    assert not (root / "empty").exists()


def test_reconcile_removes_readonly_file(default_outdir):
    root = default_outdir
    readonly = _write(root / "readonly.png")
    readonly.chmod(stat.S_IREAD)
    cleaned = drawing_paths.reconcile_outdir(root, keep_files=(), manifest=None)
    assert cleaned.files == 1
    assert not readonly.exists()


def test_reconcile_does_not_follow_directory_link(default_outdir, tmp_path):
    outside = tmp_path / "outside"
    sentinel = _write(outside / "keep.txt", b"keep")
    link = default_outdir / "linked"
    if os.name == "nt":
        try:
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                check=True,
                capture_output=True,
            )
        except (OSError, subprocess.CalledProcessError):
            pytest.skip("当前环境无法创建目录联接")
    else:
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("当前环境无法创建符号链接")
    cleaned = drawing_paths.reconcile_outdir(default_outdir, keep_files=(), manifest=None)
    assert cleaned.files == 1
    assert not os.path.lexists(link)
    assert sentinel.read_text(encoding="utf-8") == "keep"


# --------------------------------------------------------------------------- #
# flow：默认目录画完后对账
# --------------------------------------------------------------------------- #


def test_flow_default_outdir_reconciles_after_draw(default_outdir, monkeypatch):
    default = default_outdir
    log_path = default / "maafw.log"
    log_path.write_text("x", encoding="utf-8")
    vision = default / "vision"
    _write(vision / "frame.jpg", b"img")
    on_error = default / "on_error"
    _write(on_error / "2026.11.09-17.37.19.721_Node.png", b"err")

    _write(default / "old.png")
    _write(default / "old.mmd", b"graph TD")
    _write(default / "unused.log")
    _write(default / "junk" / "nested" / "x.txt")
    _write(default / "images" / "old.png")
    (default / "manifest.json").write_text("{}", encoding="utf-8")

    stem = "maafw_20261223-200000"
    out = default / f"{stem}.png"
    mmd = default / f"{stem}.mmd"
    _write(default / "images" / f"{stem}_20260101-000000.png")
    _write(default / "images" / f"{stem}-2.png")
    calls: dict = {}

    def fake_render_flow(log, *, out=None, outdir=None, options=None, mermaid=False, **kwargs):
        calls.update(log=log, outdir=outdir, mermaid=mermaid)
        target = Path(out) if out else Path(outdir) / f"{stem}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"png")
        sidecar = os.path.splitext(target)[0] + ".mmd"
        if mermaid:
            Path(sidecar).write_text("graph TD\n", encoding="utf-8")
        return FlowResult(
            path=str(target),
            mermaid=sidecar if mermaid else None,
            width=100,
            height=100,
            steps=2,
            boxes=2,
            rounds=1,
            scene_images=[MediaEntry(member="frame.jpg", data=b"img")],
        )

    def fake_export_scene_images(image_dir, image_stem, entries):
        target = Path(image_dir) / "images"
        target.mkdir(exist_ok=True)
        name = f"{image_stem}.png"
        (target / name).write_bytes(b"scene")
        return [name]

    monkeypatch.setattr(flow_cli, "render_flow", fake_render_flow)
    monkeypatch.setattr(flow_cli, "export_scene_images", fake_export_scene_images)
    code = flow_cli.main(
        [
            str(log_path),
            "--outdir",
            str(default),
            "--mermaid",
            "--no-telemetry",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert calls["log"] == str(log_path)
    assert calls["outdir"] == str(default)
    assert calls["mermaid"] is True
    # 保留：本轮产物、输入（日志/vision/on_error）与对应现场图（含同 stem 旧图）
    assert out.is_file() and mmd.is_file()
    assert (default / "images" / f"{stem}.png").is_file()
    assert (default / "images" / f"{stem}_20260101-000000.png").is_file()
    assert (default / "images" / f"{stem}-2.png").is_file()
    assert log_path.is_file() and vision.is_dir() and on_error.is_dir()
    # 删除：旧产物、无关 .log、未知子目录、旧现场图、旧 manifest（flow 不用 manifest）
    assert not (default / "old.png").exists()
    assert not (default / "old.mmd").exists()
    assert not (default / "unused.log").exists()
    assert not (default / "junk").exists()
    assert not (default / "images" / "old.png").exists()
    assert not (default / "manifest.json").exists()


def test_flow_render_error_keeps_old_content(default_outdir, monkeypatch):
    default = default_outdir
    log_path = default / "maafw.log"
    log_path.write_text("x", encoding="utf-8")
    old = _write(default / "old.png")
    _write(default / "unused.log")

    def boom(*args, **kwargs):
        raise ValueError("bad log")

    monkeypatch.setattr(flow_cli, "render_flow", boom)
    code = flow_cli.main(
        [
            str(log_path),
            "--outdir",
            str(default),
            "--no-telemetry",
            "--log-file",
            "none",
        ]
    )
    assert code == 1
    assert old.is_file()
    assert (default / "unused.log").is_file()


def test_flow_list_does_not_reconcile(default_outdir, monkeypatch):
    default = default_outdir
    log_path = default / "maafw.log"
    log_path.write_text("x", encoding="utf-8")
    old = _write(default / "old.png")
    _write(default / "unused.log")
    monkeypatch.setattr(flow_cli, "render_flow", lambda *a, **k: "steps")
    code = flow_cli.main(
        [
            str(log_path),
            "--outdir",
            str(default),
            "--list",
            "--no-telemetry",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert old.is_file()
    assert (default / "unused.log").is_file()


# --------------------------------------------------------------------------- #
# cases：单包 / 批量默认目录
# --------------------------------------------------------------------------- #


def test_cases_single_package_default_outdir_reconciles(default_outdir, monkeypatch):
    default = default_outdir
    case_dir = default / "case1"
    log = case_dir / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    _write(case_dir / "on_error" / "2026.11.09-17.37.19.721_Node.png", b"err")

    _write(default / "old.png")
    _write(default / "old.mmd", b"graph TD")
    _write(default / "unused.log")
    _write(default / "junk" / "x.txt")
    _write(default / "images" / "old.png")
    (default / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 2,
                "cases": {
                    "old.png": {
                        "issue": "",
                        "origin": "case",
                        "mermaid": str(default / "old.mmd"),
                    }
                },
                "images": {"old.png": {"issue": "", "origin": "case"}},
            }
        ),
        encoding="utf-8",
    )
    name = "case1_命中日志.png"
    calls: dict = {}
    _patch_cases_common(monkeypatch)
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="case1", log_path=str(log))
    )
    monkeypatch.setattr(
        cases_cli,
        "run_case",
        _fake_run_case(name=name, mmd=True, calls=calls),
    )
    monkeypatch.setattr(
        cases_cli,
        "_failure_event",
        lambda *a, **k: SimpleNamespace(
            ts=datetime(2026, 11, 9, 17, 37, 19), name="", action=""
        ),
    )

    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--outdir",
            str(default),
            "--mermaid",
            "--no-telemetry",
            "--no-local-release",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    # 非 bulk 也把 kept 传下去（旧实现只有 bulk 传）
    assert isinstance(calls["kept"], set)
    # 保留：本轮流程图 + 边文件 + 本地任务现场图 + 输入 + manifest
    assert (default / name).is_file()
    assert (default / "case1_命中日志.mmd").is_file()
    assert (default / "images" / name).is_file()
    assert log.is_file()
    assert (case_dir / "on_error" / "2026.11.09-17.37.19.721_Node.png").is_file()
    assert (default / "manifest.json").is_file()
    # 删除：旧产物/旧现场图/无关 .log/未知目录
    assert not (default / "old.png").exists()
    assert not (default / "old.mmd").exists()
    assert not (default / "unused.log").exists()
    assert not (default / "junk").exists()
    assert not (default / "images" / "old.png").exists()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "old.png" not in manifest["cases"]
    assert "old.png" not in manifest["images"]
    assert name in manifest["cases"]
    assert name in manifest["images"]


def test_cases_single_package_failure_keeps_old_artifacts(default_outdir, monkeypatch):
    default = default_outdir
    log = default / "case1" / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    old = _write(default / "old.png")
    _write(default / "unused.log")
    _write(default / "images" / "old.png")
    old_manifest = {
        "schema": 2,
        "cases": {"old.png": {"issue": "", "origin": "case"}},
        "images": {"old.png": {"issue": "", "origin": "case"}},
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="case1", log_path=str(log))
    )
    monkeypatch.setattr(
        cases_cli, "run_case", _fake_run_case(name="x.png", failure=True)
    )
    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--outdir",
            str(default),
            "--no-telemetry",
            "--no-local-release",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 1
    assert old.is_file()
    assert (default / "unused.log").is_file()
    assert (default / "images" / "old.png").is_file()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "old.png" in manifest["cases"]
    assert "old.png" in manifest["images"]


def test_cases_custom_outdir_is_not_cleaned(tmp_path, monkeypatch):
    custom = tmp_path / "custom"
    custom.mkdir()
    log = tmp_path / "case1" / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    old = _write(custom / "old.png")
    _write(custom / "unused.log")
    old_manifest = {"schema": 2, "cases": {"old.png": {"issue": "", "origin": "case"}}}
    (custom / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="case1", log_path=str(log))
    )
    monkeypatch.setattr(cases_cli, "run_case", _fake_run_case(name="new.png"))
    monkeypatch.setattr(cases_cli, "_failure_event", lambda *a, **k: None)
    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--outdir",
            str(custom),
            "--no-telemetry",
            "--no-local-release",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert old.is_file()
    assert (custom / "unused.log").is_file()
    assert (custom / "new.png").is_file()
    manifest = json.loads((custom / "manifest.json").read_text(encoding="utf-8"))
    assert "old.png" in manifest["cases"]
    assert "new.png" in manifest["cases"]


def test_cases_no_prune_is_not_cleaned(default_outdir, monkeypatch):
    default = default_outdir
    log = default / "case1" / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    old = _write(default / "old.png")
    _write(default / "unused.log")
    _patch_cases_common(monkeypatch)
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="case1", log_path=str(log))
    )
    monkeypatch.setattr(cases_cli, "run_case", _fake_run_case(name="new.png"))
    monkeypatch.setattr(cases_cli, "_failure_event", lambda *a, **k: None)
    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--outdir",
            str(default),
            "--no-prune",
            "--no-telemetry",
            "--no-local-release",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert old.is_file()
    assert (default / "unused.log").is_file()
    assert (default / "new.png").is_file()


def _card(short_id: str, label: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        short_id=short_id,
        title=f"Maa task failed: {label or 'Test'}",
        label=label,
        node_name="",
        stage="",
        count=1,
        status="unresolved",
        last_seen="2026-11-09T09:37:19Z",
        received="2026-11-09T09:37:19Z",
        release="MFA@v2.16.1+MaaAshArms@v1.0.0-beta.99",
        permalink=f"https://example.invalid/{short_id}",
        failure_task_id=None,
        failure_node_id=None,
        event_id=f"event-{short_id}",
    )


class _TelemetryStub:
    def __init__(self, cards):
        self.cards = cards

    def load_index(self):
        return {"issues": {}}

    def load_cards(self, data):
        return list(self.cards)

    def annotate(self, *args, **kwargs):
        return SimpleNamespace(
            warnings=[], matches=[], chosen="", version="", card=None, notes=[]
        )

    def format_matches(self, *args, **kwargs):
        return None

    def card_notes(self, card, extra):
        return []

    def _parse_time(self, text):
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))

    def _utc_offset(self):
        from datetime import timedelta

        return timedelta(0)


def _patch_bulk(monkeypatch, cards, *, fail_issues: set[str] = frozenset()):
    stub = _TelemetryStub(cards)
    monkeypatch.setattr(cases_cli, "_telemetry_module", lambda: stub)
    monkeypatch.setattr(cases_overview, "_telemetry_module", lambda: stub)
    monkeypatch.setattr(cases_cli, "_evidence_case", lambda *a, **k: None)
    monkeypatch.setattr(cases_cli, "_evidence_scene", lambda *a, **k: [])
    monkeypatch.setattr(cases_cli, "_scene_anchor", lambda *a, **k: (None, False))
    monkeypatch.setattr(cases_cli, "_fetch_evidence", lambda *a, **k: None)
    monkeypatch.setattr(cases_overview, "_evidence_case", lambda *a, **k: None)
    monkeypatch.setattr(cases_overview, "_evidence_on_error", lambda *a, **k: [])

    def fake_render_overview(
        target, *, title, subtitle, fields, images, notes, mermaid=False, **kwargs
    ):
        if any(issue in title for issue in fail_issues):
            raise ValueError("overview render failed")
        Path(target).write_bytes(b"png")
        mmd = None
        if mermaid:
            mmd = os.path.splitext(target)[0] + ".mmd"
            Path(mmd).write_text("graph TD\n", encoding="utf-8")
        return FlowResult(
            path=target,
            mermaid=mmd,
            width=10,
            height=10,
            steps=1,
            boxes=1,
            rounds=1,
            trace="t",
            trace_stages={"raster_impl": "r", "card": "c"},
        )

    monkeypatch.setattr(cases_overview, "render_overview", fake_render_overview)
    return stub


def test_cases_non_bulk_no_output_skips_default_reconcile(default_outdir, monkeypatch):
    default = default_outdir
    log = default / "case1" / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    old = _write(default / "old.png")
    _write(default / "old.mmd", b"g")
    _write(default / "unused.log")
    _write(default / "images" / "old.png")
    old_manifest = {
        "schema": 2,
        "cases": {"old.png": {"issue": "PYTHON-AA", "origin": "case"}},
        "images": {"old.png": {"issue": "PYTHON-AA", "origin": "case"}},
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="case1", log_path=str(log))
    )
    stub = _TelemetryStub([])
    card = SimpleNamespace(
        short_id="PYTHON-AA",
        release="MFA@v2.16.1+MaaAshArms@v1.0.0-beta.50",
        label="",
    )
    stub.annotate = lambda *a, **k: SimpleNamespace(
        warnings=[], matches=[], chosen="PYTHON-AA", version="", card=card, notes=[]
    )
    monkeypatch.setattr(cases_cli, "_telemetry_module", lambda: stub)
    monkeypatch.setattr(
        cases_cli, "run_case", lambda *a, **k: pytest.fail("不应绘制")
    )
    monkeypatch.setattr(
        cases_cli, "reconcile_outdir", lambda *a, **k: pytest.fail("不应清理")
    )
    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--outdir",
            str(default),
            "--telemetry-offline",
            "--telemetry-version",
            ">=v1.0.0-beta.99",
            "--no-local-release",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert old.is_file()
    assert (default / "unused.log").is_file()
    assert (default / "images" / "old.png").is_file()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "old.png" in manifest["cases"]
    assert "old.png" in manifest["images"]


def test_cases_bulk_job_render_failure_keeps_its_issue_artifacts(
    default_outdir, monkeypatch
):
    default = default_outdir
    case_dir = default / "case1"
    log = case_dir / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    _write(default / "PYTHON-AA_old.png")
    _write(default / "PYTHON-AA_old.mmd", b"g")
    _write(default / "PYTHON-AA.png")
    _write(default / "PYTHON-AA.mmd", b"g")
    _write(default / "PYTHON-ZZ.png")
    _write(default / "PYTHON-ZZ.mmd", b"g")
    _write(default / "old.png")
    _write(default / "unused.log")
    _write(default / "junk" / "x.txt")
    _write(default / "images" / "PYTHON-AA_old.png")
    _write(default / "images" / "PYTHON-CC_old.png")
    _write(default / "images" / "local_old.png")
    old_manifest = {
        "schema": 2,
        "cases": {
            "PYTHON-AA_old.png": {
                "issue": "PYTHON-AA",
                "origin": "bulk",
                "mermaid": str(default / "PYTHON-AA_old.mmd"),
            },
            "PYTHON-ZZ.png": {
                "issue": "PYTHON-ZZ",
                "origin": "bulk",
                "mermaid": str(default / "PYTHON-ZZ.mmd"),
            },
        },
        "images": {
            "PYTHON-AA_old.png": {"issue": "PYTHON-AA", "origin": "bulk"},
            "PYTHON-CC_old.png": {"issue": "PYTHON-CC", "origin": "bulk"},
            "local_old.png": {"issue": "", "origin": "case"},
        },
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    stub = _patch_bulk(monkeypatch, [_card("PYTHON-CC")])
    card_aa = _card("PYTHON-AA", label="Test")
    stub.annotate = lambda *a, **k: SimpleNamespace(
        warnings=[], matches=[], chosen="PYTHON-AA", version="", card=card_aa, notes=[]
    )
    tasks = [
        TaskRef(
            px="Px1",
            task_id=1,
            entry="TaskX",
            first_ts=datetime(2026, 11, 9, 9, 0, 0),
        )
    ]
    monkeypatch.setattr(cases_cli, "scan_tasks", lambda *a, **k: tasks)
    monkeypatch.setattr(
        cases_cli, "load_case", lambda *a, **k: Case(label="case1", log_path=str(log))
    )

    def boom(*args, **kwargs):
        raise ValueError("job render failed")

    monkeypatch.setattr(cases_cli, "run_case", boom)
    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--telemetry-bulk",
            "--telemetry-offline",
            "--no-fetch-evidence",
            "--no-local-release",
            "--outdir",
            str(default),
            "--mermaid",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 1
    assert (default / "PYTHON-CC.png").is_file()
    assert (default / "PYTHON-CC.mmd").is_file()
    # 渲染失败的 issue PYTHON-AA：有记录与无记录旧产物都保留，旧现场图也保留
    assert (default / "PYTHON-AA_old.png").is_file()
    assert (default / "PYTHON-AA_old.mmd").is_file()
    assert (default / "PYTHON-AA.png").is_file()
    assert (default / "PYTHON-AA.mmd").is_file()
    assert (default / "images" / "PYTHON-AA_old.png").is_file()
    # 当前 cards 内本轮没确认新图的 issue 旧现场图保留
    assert (default / "images" / "PYTHON-CC_old.png").is_file()
    # 集合外/无主/无关文件删除
    assert not (default / "PYTHON-ZZ.png").exists()
    assert not (default / "PYTHON-ZZ.mmd").exists()
    assert not (default / "old.png").exists()
    assert not (default / "unused.log").exists()
    assert not (default / "junk").exists()
    assert not (default / "images" / "local_old.png").exists()
    assert log.is_file()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "PYTHON-AA_old.png" in manifest["cases"]
    assert "PYTHON-CC.png" in manifest["cases"]
    assert "PYTHON-ZZ.png" not in manifest["cases"]
    assert "PYTHON-AA_old.png" in manifest["images"]
    assert "PYTHON-CC_old.png" in manifest["images"]
    assert "local_old.png" not in manifest["images"]


def test_cases_bulk_scan_failure_maps_issue_from_case_source(
    default_outdir, monkeypatch
):
    default = default_outdir
    case_dir = default / "case1"
    log = case_dir / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    _write(default / "PYTHON-AA_old.png")
    _write(default / "PYTHON-AA_old.mmd", b"g")
    _write(default / "PYTHON-ZZ.png")
    _write(default / "old.png")
    _write(default / "unused.log")
    _write(default / "images" / "PYTHON-AA_old.png")
    _write(default / "images" / "local_old.png")
    old_manifest = {
        "schema": 2,
        "cases": {
            "PYTHON-AA_old.png": {
                "issue": "PYTHON-AA",
                "origin": "bulk",
                "mermaid": str(default / "PYTHON-AA_old.mmd"),
                # 包目录名不是问题号：靠旧记录的来源对上 case.describe()
                "fingerprint": {"source": str(case_dir)},
            }
        },
        "images": {
            "PYTHON-AA_old.png": {"issue": "PYTHON-AA", "origin": "bulk"},
            "local_old.png": {"issue": "", "origin": "case"},
        },
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    _patch_bulk(monkeypatch, [_card("PYTHON-CC")])
    monkeypatch.setattr(
        cases_cli,
        "load_case",
        lambda *a, **k: Case(label="case1", root=str(case_dir), log_path=str(log)),
    )

    def scan_boom(*args, **kwargs):
        raise OSError("scan tasks failed")

    monkeypatch.setattr(cases_cli, "scan_tasks", scan_boom)
    code = cases_cli.main(
        [
            "--case",
            str(log),
            "--telemetry-bulk",
            "--telemetry-offline",
            "--no-fetch-evidence",
            "--no-local-release",
            "--outdir",
            str(default),
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 1
    assert (default / "PYTHON-CC.png").is_file()
    assert (default / "PYTHON-AA_old.png").is_file()
    assert (default / "PYTHON-AA_old.mmd").is_file()
    assert (default / "images" / "PYTHON-AA_old.png").is_file()
    assert not (default / "PYTHON-ZZ.png").exists()
    assert not (default / "old.png").exists()
    assert not (default / "unused.log").exists()
    assert not (default / "images" / "local_old.png").exists()
    assert log.is_file()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "PYTHON-AA_old.png" in manifest["cases"]
    assert "PYTHON-AA_old.png" in manifest["images"]
    assert "PYTHON-CC.png" in manifest["cases"]


def test_cases_bulk_default_outdir_reconciles_and_keeps_failed_issue(
    default_outdir, monkeypatch
):
    default = default_outdir
    _write(default / "PYTHON-AA_task1.png")
    _write(default / "PYTHON-AA_task1.mmd", b"g")
    _write(default / "PYTHON-BB.png")
    _write(default / "PYTHON-BB.mmd", b"g")
    _write(default / "PYTHON-BB_Test.png")
    _write(default / "PYTHON-BB_Test.mmd", b"g")
    _write(default / "PYTHON-ZZ.png")
    _write(default / "PYTHON-ZZ.mmd", b"g")
    _write(default / "unused.log")
    _write(default / "junk" / "x.txt")
    _write(default / "images" / "PYTHON-AA_Test.png")
    _write(default / "images" / "PYTHON-BB_Test.png")
    _write(default / "images" / "PYTHON-ZZ_Test.png")
    _write(default / "images" / "local_old.png")
    _write(default / "evidence" / "keep.txt")
    old_manifest = {
        "schema": 2,
        "cases": {
            "PYTHON-AA_task1.png": {
                "issue": "PYTHON-AA",
                "origin": "case",
                "mermaid": str(default / "PYTHON-AA_task1.mmd"),
            },
            "PYTHON-BB_Test.png": {
                "issue": "PYTHON-BB",
                "origin": "bulk",
                "mermaid": str(default / "PYTHON-BB_Test.mmd"),
            },
            "PYTHON-ZZ.png": {
                "issue": "PYTHON-ZZ",
                "origin": "bulk",
                "mermaid": str(default / "PYTHON-ZZ.mmd"),
            },
        },
        "images": {
            "PYTHON-AA_Test.png": {"issue": "PYTHON-AA", "origin": "bulk"},
            "PYTHON-BB_Test.png": {"issue": "PYTHON-BB", "origin": "bulk"},
            "PYTHON-ZZ_Test.png": {"issue": "PYTHON-ZZ", "origin": "bulk"},
            "local_old.png": {"issue": "", "origin": "case"},
        },
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    _patch_bulk(
        monkeypatch,
        [_card("PYTHON-AA"), _card("PYTHON-BB", label="Test")],
        fail_issues={"PYTHON-BB"},
    )
    code = cases_cli.main(
        [
            "--telemetry-bulk",
            "--telemetry-offline",
            "--no-fetch-evidence",
            "--no-local-release",
            "--outdir",
            str(default),
            "--evidence-dir",
            str(default / "evidence"),
            "--mermaid",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    # 有一个 issue 画失败：返回 1，但失败 issue 的旧图与旧现场图保留
    assert code == 1
    # 本轮成功产物
    assert (default / "PYTHON-AA.png").is_file()
    assert (default / "PYTHON-AA.mmd").is_file()
    # 原输入目录（--evidence-dir）整棵保留
    assert (default / "evidence" / "keep.txt").is_file()
    assert (default / "manifest.json").is_file()
    # 失败 issue 的旧图：有记录 + 无记录（按批量命名认归属）都保留
    assert (default / "PYTHON-BB_Test.png").is_file()
    assert (default / "PYTHON-BB_Test.mmd").is_file()
    assert (default / "PYTHON-BB.png").is_file()
    assert (default / "PYTHON-BB.mmd").is_file()
    # 旧现场图：失败 issue 与当前 issue（本轮没确认新图）保留；无主旧图、集合外 issue 删除
    assert (default / "images" / "PYTHON-BB_Test.png").is_file()
    assert (default / "images" / "PYTHON-AA_Test.png").is_file()
    assert not (default / "images" / "PYTHON-ZZ_Test.png").exists()
    assert not (default / "images" / "local_old.png").exists()
    # 不在本轮保留集合内的旧产物/旧图/无关文件/未知目录删除
    assert not (default / "PYTHON-AA_task1.png").exists()
    assert not (default / "PYTHON-AA_task1.mmd").exists()
    assert not (default / "PYTHON-ZZ.png").exists()
    assert not (default / "PYTHON-ZZ.mmd").exists()
    assert not (default / "unused.log").exists()
    assert not (default / "junk").exists()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "PYTHON-AA.png" in manifest["cases"]
    assert "PYTHON-BB_Test.png" in manifest["cases"]
    assert "PYTHON-AA_task1.png" not in manifest["cases"]
    assert "PYTHON-ZZ.png" not in manifest["cases"]
    assert "PYTHON-AA_Test.png" in manifest["images"]
    assert "PYTHON-BB_Test.png" in manifest["images"]
    assert "PYTHON-ZZ_Test.png" not in manifest["images"]
    assert "local_old.png" not in manifest["images"]


def test_cases_bulk_empty_cards_does_not_clean(default_outdir, monkeypatch):
    default = default_outdir
    old = _write(default / "old.png")
    _write(default / "old.mmd", b"g")
    _write(default / "unused.log")
    _write(default / "junk" / "x.txt")
    _write(default / "images" / "old.png")
    old_manifest = {
        "schema": 2,
        "cases": {"old.png": {"issue": "PYTHON-OLD", "origin": "bulk"}},
        "images": {"old.png": {"issue": "PYTHON-OLD", "origin": "bulk"}},
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    _patch_cases_common(monkeypatch)
    _patch_bulk(monkeypatch, [])
    code = cases_cli.main(
        [
            "--telemetry-bulk",
            "--telemetry-offline",
            "--no-fetch-evidence",
            "--no-local-release",
            "--outdir",
            str(default),
            "--mermaid",
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert old.is_file()
    assert (default / "old.mmd").is_file()
    assert (default / "unused.log").is_file()
    assert (default / "junk" / "x.txt").is_file()
    assert (default / "images" / "old.png").is_file()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "old.png" in manifest["cases"]
    assert "old.png" in manifest["images"]


def test_cases_bulk_clean_flow_still_clears_before_drawing(tmp_path, monkeypatch):
    custom = tmp_path / "custom"
    custom.mkdir()
    _write(custom / "old.png")
    _write(custom / "old.mmd", b"g")
    _write(custom / "keep.log")
    _write(custom / "sub" / "x.txt")
    _write(custom / "images" / "old.png")
    _write(custom / "manifest.json", b"{}")
    _patch_cases_common(monkeypatch)
    _patch_bulk(monkeypatch, [])
    code = cases_cli.main(
        [
            "--telemetry-bulk",
            "--clean-flow",
            "--telemetry-offline",
            "--no-fetch-evidence",
            "--no-local-release",
            "--outdir",
            str(custom),
            "--no-release-mark",
            "--log-file",
            "none",
        ]
    )
    assert code == 0
    assert not (custom / "old.png").exists()
    assert not (custom / "old.mmd").exists()
    assert not (custom / "images" / "old.png").exists()
    assert (custom / "keep.log").is_file()
    assert (custom / "sub" / "x.txt").is_file()
    assert (custom / "manifest.json").is_file()


# --------------------------------------------------------------------------- #
# latest：默认目录画完后对账
# --------------------------------------------------------------------------- #


def test_latest_default_outdir_reconciles_after_success(default_outdir, monkeypatch):
    default = default_outdir
    debug = default / "debug"
    log = debug / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    _write(debug / "vision" / "frame.jpg", b"img")
    _write(debug / "on_error" / "2026.01.01-09.00.10.000_Node.png", b"err")
    _write(default / "old.png")
    _write(default / "old.mmd", b"g")
    _write(default / "unused.log")
    _write(default / "junk" / "x.txt")
    _write(default / "images" / "old.png")
    (default / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 2,
                "cases": {"old.png": {"issue": "", "origin": "case"}},
                "images": {"old.png": {"issue": "", "origin": "case"}},
            }
        ),
        encoding="utf-8",
    )
    name = "TaskX_task7_pxPx1.png"
    candidate = _candidate(log)
    monkeypatch.setattr(latest_cli, "discover_logs", lambda *a, **k: [str(log)])
    monkeypatch.setattr(latest_cli, "collect_candidates", lambda *a, **k: [candidate])
    monkeypatch.setattr(latest_cli, "run_case", _fake_run_case(name=name, mmd=True))

    def fake_export(image_dir, image_stem, entries):
        target = Path(image_dir) / "images"
        target.mkdir(exist_ok=True)
        image = f"{image_stem}.png"
        (target / image).write_bytes(b"scene")
        return [image]

    monkeypatch.setattr(latest_cli, "export_scene_images", fake_export)
    code = latest_cli.main(
        ["--outdir", str(default), "--mermaid", "--log-file", "none"]
    )
    assert code == 0
    assert (default / name).is_file()
    assert (default / "TaskX_task7_pxPx1.mmd").is_file()
    assert (default / "images" / name).is_file()
    # 输入日志所在目录 `debug/` 整棵保留（含 vision/、on_error/）
    assert log.is_file()
    assert (debug / "vision" / "frame.jpg").is_file()
    assert (debug / "on_error" / "2026.01.01-09.00.10.000_Node.png").is_file()
    assert (default / "manifest.json").is_file()
    # 旧产物、旧现场图、无关 .log 与未知目录删除
    assert not (default / "old.png").exists()
    assert not (default / "old.mmd").exists()
    assert not (default / "unused.log").exists()
    assert not (default / "junk").exists()
    assert not (default / "images" / "old.png").exists()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert "old.png" not in manifest["cases"]
    assert "old.png" not in manifest["images"]
    assert name in manifest["cases"]
    # latest 用 flow 的 export_scene_images（不写 manifest images 记录），只留磁盘现场图
    assert manifest["images"] == {}


def test_latest_default_outdir_keeps_skipped_scene_images(default_outdir, monkeypatch):
    default = default_outdir
    debug = default / "debug"
    log = debug / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    name = "TaskX_task7_pxPx1.png"
    stem = "TaskX_task7_pxPx1"
    _write(default / name)
    _write(default / f"{stem}.mmd", b"g")
    old_image = _write(default / "images" / f"{stem}_20260101-000000.png")
    other_image = _write(default / "images" / "other.png")
    old = _write(default / "old.png")
    (default / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 2,
                "cases": {
                    name: {
                        "issue": "",
                        "origin": "case",
                        "mermaid": str(default / f"{stem}.mmd"),
                    },
                    "old.png": {"issue": "", "origin": "case"},
                },
                "images": {
                    f"{stem}_20260101-000000.png": {"issue": "", "origin": "case"},
                    "other.png": {"issue": "", "origin": "case"},
                },
            }
        ),
        encoding="utf-8",
    )
    candidate = _candidate(log)
    monkeypatch.setattr(latest_cli, "discover_logs", lambda *a, **k: [str(log)])
    monkeypatch.setattr(latest_cli, "collect_candidates", lambda *a, **k: [candidate])

    def skipped_run(case, options, *, outdir, manifest, kept=None, **kwargs):
        if kept is not None:
            kept.add(name)
        return None

    def must_not_export(*args, **kwargs):
        raise AssertionError("manifest 跳过时不应重导/覆盖现场图")

    monkeypatch.setattr(latest_cli, "run_case", skipped_run)
    monkeypatch.setattr(latest_cli, "export_scene_images", must_not_export)
    code = latest_cli.main(["--outdir", str(default), "--log-file", "none"])
    assert code == 0
    assert (default / name).is_file()
    assert (default / f"{stem}.mmd").is_file()
    # 跳过时保留同 stem 的旧现场图（keep_stems），无关旧现场图仍删
    assert old_image.is_file()
    assert not other_image.exists()
    assert not old.exists()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert name in manifest["cases"]
    assert "old.png" not in manifest["cases"]
    assert f"{stem}_20260101-000000.png" in manifest["images"]
    assert "other.png" not in manifest["images"]


def test_latest_default_outdir_skips_cleanup_on_failure(default_outdir, monkeypatch):
    default = default_outdir
    debug = default / "debug"
    log = debug / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    old = _write(default / "old.png")
    _write(default / "unused.log")
    _write(default / "images" / "old.png")
    old_manifest = {
        "schema": 2,
        "cases": {"old.png": {"issue": "", "origin": "case"}},
        "images": {"old.png": {"issue": "", "origin": "case"}},
    }
    (default / "manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    candidate = _candidate(log)
    monkeypatch.setattr(latest_cli, "discover_logs", lambda *a, **k: [str(log)])
    monkeypatch.setattr(latest_cli, "collect_candidates", lambda *a, **k: [candidate])
    monkeypatch.setattr(
        latest_cli, "run_case", _fake_run_case(name="never.png", failure=True)
    )
    code = latest_cli.main(["--outdir", str(default), "--log-file", "none"])
    assert code == 1
    assert old.is_file()
    assert (default / "unused.log").is_file()
    assert (default / "images" / "old.png").is_file()
    manifest = json.loads((default / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cases"] == old_manifest["cases"]
    assert manifest["images"] == old_manifest["images"]


def test_latest_list_does_not_clean(default_outdir, monkeypatch):
    default = default_outdir
    log = default / "debug" / "maafw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    old = _write(default / "old.png")
    candidate = _candidate(log)
    monkeypatch.setattr(latest_cli, "discover_logs", lambda *a, **k: [str(log)])
    monkeypatch.setattr(latest_cli, "collect_candidates", lambda *a, **k: [candidate])
    assert (
        latest_cli.main(["--outdir", str(default), "--list", "--log-file", "none"]) == 0
    )
    assert old.is_file()
