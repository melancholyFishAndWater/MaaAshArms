"""`rounds.py` 的实现：真实日志的派发成本统计。

入口仍是 `tools/perf/lib/rounds.py`（命令行与用法见 `tools/perf/README.md`）；
这里按职责拆成 consts / logs / scope / report / cli 五块，避免单文件过长。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .cli import main

__all__ = ["main"]


def __getattr__(name: str) -> Any:
    """按需导出 `main`：`waits` 只复用 `rounds_lib.scope`，不需要为导入连 `cli` 一起加载。"""
    if name == "main":
        from .cli import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
