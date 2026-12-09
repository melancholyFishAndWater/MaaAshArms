"""两种 GUI 的发布布局与原生库复用契约（合成文件，不启动 GUI）。"""

import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def installer(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    monkeypatch.setattr(sys, "argv", ["install.py", "v0-test", "win", "x86_64"])
    # 同目录副本在原子替换前也执行相同契约。
    source = ROOT / "tools" / "install.new.py"
    if not source.exists():
        source = ROOT / "tools" / "install.py"
    return runpy.run_path(str(source), run_name="package_test")


@pytest.mark.parametrize("gui", ["MFAA", "MXU"])
@pytest.mark.parametrize("platform,arch,tag,suffix", [
    ("win", "x86_64", "win-x64", ".exe"),
    ("win", "aarch64", "win-arm64", ".exe"),
    ("linux", "x86_64", "linux-x64", ""),
    ("linux", "aarch64", "linux-arm64", ""),
    ("macos", "x86_64", "osx-x64", ""),
    ("macos", "aarch64", "osx-arm64", ""),
])
def test_gui_native_layout(installer, tmp_path, gui, platform, arch, tag, suffix):
    state = installer["install_deps"].__globals__
    state.update(working_dir=tmp_path, install_path=tmp_path / "package", os_name=platform, arch=arch)
    state["install_path"].mkdir()
    state["ARGS"].mxu_dir = tmp_path / "gui" if gui == "MXU" else None
    licenses = tmp_path / "assets" / "licenses"
    licenses.mkdir(parents=True)
    for name in ("MXU-LICENSE", "MXU-NOTICE"):
        (licenses / name).write_text("upstream license notice\n")
    deps = tmp_path / "deps"
    (deps / "bin" / "plugins").mkdir(parents=True)
    (deps / "share" / "MaaAgentBinary").mkdir(parents=True)
    (deps / "share" / "MaaAgentBinary" / "agent").write_text("binary")
    lib_suffix = {"win": ".dll", "linux": ".so", "macos": ".dylib"}[platform]
    prefix = "" if platform == "win" else "lib"
    for stem in ("MaaFramework", "MaaAgentServer"):
        (deps / "bin" / f"{prefix}{stem}{lib_suffix}").write_text("library")
    (deps / "bin" / "plugins" / "plugin").write_text("plugin")
    gui_dir = tmp_path / "gui"
    if gui == "MXU" and platform == "macos":
        exe = gui_dir / "mxu.app" / "Contents" / "MacOS" / "mxu"
    else:
        exe = gui_dir / f"{'mxu' if gui == 'MXU' else 'MFAAvalonia'}{suffix}"
    exe.parent.mkdir(parents=True)
    exe.write_text("gui")
    (gui_dir / "archive.zip").write_text("do not ship MXU download archive")
    installer["install_mxu" if gui == "MXU" else "install_mfa"](gui_dir)
    installer["install_deps"]()
    package = state["install_path"]
    native = package / "maafw" if gui == "MXU" else package / "runtimes" / tag / "native"
    assert (native / f"{prefix}MaaFramework{lib_suffix}").read_text() == "library"
    assert (package / f"MaaAshArms{suffix}").read_text() == "gui"
    binary = native / "MaaAgentBinary" if gui == "MXU" else package / "libs" / "MaaAgentBinary"
    assert (binary / "agent").is_file()
    plugins = native / "plugins" if gui == "MXU" else package / "plugins" / tag
    assert (plugins / "plugin").is_file()
    if gui == "MXU":
        assert not (package / "archive.zip").exists()
        assert not (package / "runtimes").exists()
        assert (package / "MXU-LICENSE").read_text() == "upstream license notice\n"
        assert "https://github.com/MaaXYZ/MXU/tree/v2.12.3" in (package / "MXU-NOTICE").read_text()


@pytest.mark.parametrize("gui,conflict", [("mxu", "runtimes"), ("mfa", "maafw")])
def test_reject_mixed_gui_output(installer, tmp_path, gui, conflict):
    state = installer["install_deps"].__globals__
    state["install_path"] = tmp_path
    (tmp_path / conflict).mkdir()
    with pytest.raises(SystemExit, match="clean install directory"):
        installer[f"install_{gui}"](tmp_path / "gui")
    assert not (tmp_path / "MaaAshArms.exe").exists()


def test_missing_mxu_is_fatal(installer, tmp_path):
    installer["install_mxu"].__globals__["install_path"] = tmp_path
    with pytest.raises(SystemExit, match="MXU executable not found"):
        installer["install_mxu"](tmp_path)


def test_gui_arguments_are_exclusive(installer, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["install.py", "v0-test", "win", "x86_64", "--mfa-dir", "MFA", "--mxu-dir", "MXU"])
    with pytest.raises(SystemExit):
        installer["parse_args"]()


def test_agent_finds_mxu_native_libraries(tmp_path, monkeypatch):
    source = ROOT / "agent" / "maafw_paths.new.py"
    if not source.exists():
        source = ROOT / "agent" / "maafw_paths.py"
    module = runpy.run_path(str(source))
    names = module["library_names"]()
    monkeypatch.delenv("MAAFW_BINARY_PATH", raising=False)
    native = tmp_path / "maafw"
    native.mkdir()
    for name in names:
        (native / name).write_text("library")
    assert module["find_maafw_library_dir"](tmp_path) == native
    assert module["ensure_maafw_binary_path"](tmp_path) == native
    (native / names[1]).unlink()
    assert module["find_maafw_library_dir"](tmp_path) is None
