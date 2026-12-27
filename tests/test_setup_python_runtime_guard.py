"""setup_python_runtime 的 --dest 防护：不能清空仓库源码目录。"""
from __future__ import annotations

from pathlib import Path

import pytest

from tools.ci import setup_python_runtime


def test_guard_dest_rejects_repo_source_dirs() -> None:
    repo_root = Path(setup_python_runtime.__file__).resolve().parents[2]
    for name in ("tools", "assets", "agent", "tests"):
        with pytest.raises(setup_python_runtime.SetupError):
            setup_python_runtime.guard_dest(repo_root / name)


def test_guard_dest_allows_runtime_output() -> None:
    repo_root = Path(setup_python_runtime.__file__).resolve().parents[2]
    setup_python_runtime.guard_dest(repo_root / ".python-runtime")


@pytest.mark.parametrize("relative", ["temp", "temp/."])
def test_guard_dest_rejects_temp_root(relative: str) -> None:
    repo_root = Path(setup_python_runtime.__file__).resolve().parents[2]
    with pytest.raises(setup_python_runtime.SetupError, match="temp/"):
        setup_python_runtime.guard_dest(repo_root / relative)


@pytest.mark.parametrize(
    "relative", [".python-runtime", ".python-runtime/runtime-x", "temp/runtime-x"]
)
def test_guard_dest_allows_runtime_output_children(relative: str) -> None:
    repo_root = Path(setup_python_runtime.__file__).resolve().parents[2]
    setup_python_runtime.guard_dest(repo_root / relative)
