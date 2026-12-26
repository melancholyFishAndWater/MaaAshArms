"""产物路径保护：`rounds` / `waits` 的 `--json` 等产物不能覆盖输入，也不能写 `debug/`。

两个子命令都只读分析日志；把分析结果写回日志所在目录会截断下一次分析要读的文件。
`waits` 原先自带这份判断，`rounds` 没有，这里统一成一份，参数与退出码由调用方决定。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_LOG_DIR = REPO_ROOT / "debug"

# 这几个名字是 pipeline / interface 的定义文件，写到这些名字会改掉只读分析的输入。
_PROTECTED_NAMES = {"interface.json", "default_pipeline.json"}


def output_error(target: str, inputs: list[Path]) -> str | None:
    """产物路径保护：不写 debug/、不覆盖输入日志或 pipeline 定义。

    除仓库 `debug/` 与输入日志同路径外，还拒绝：

    - 任意路径里含名为 `debug` 的目录（如 `D:/MaaAshArms/debug/out.json`、`assets/debug/out.json`）；
    - 输入日志所在目录（同目录里其它文件也可能是日志）、目录里已有 maafw 日志；
    - `*pipeline*` 目录 / `interface.json` / `default_pipeline.json`；
    - 仓库内除 `temp/` 以外的任何落点（只读分析不该改写 assets、源码或配置）。
    """
    try:
        resolved = Path(target).resolve()
    except OSError:
        return None
    try:
        debug_root = DEFAULT_LOG_DIR.resolve()
    except OSError:
        debug_root = DEFAULT_LOG_DIR
    if resolved.is_relative_to(debug_root):
        return f"产物不能写 {DEFAULT_LOG_DIR}（只读分析）；请写到 temp/ 或显式路径"
    parts = {part.casefold() for part in resolved.parts}
    if "debug" in parts:
        return f"产物不能写 debug 目录（只读分析）：{resolved}"
    if resolved.name.casefold() in _PROTECTED_NAMES:
        return f"产物不能覆盖 pipeline / interface 定义：{resolved}"
    if "pipeline" in parts:
        return f"产物不能写 pipeline 目录：{resolved}"
    try:
        resolved.relative_to(REPO_ROOT)
    except ValueError:
        pass
    else:
        if not resolved.is_relative_to(REPO_ROOT / "temp"):
            return f"仓库内的产物只允许写到 temp/（只读分析不改源码）：{resolved}"
    for path in inputs:
        try:
            input_path = path.resolve()
        except OSError:
            continue
        if input_path == resolved:
            return f"产物路径与输入日志相同：{path}"
        if input_path.parent == resolved.parent:
            return f"产物不能与输入日志写在同一目录：{input_path.parent}"
    try:
        if any(resolved.parent.glob("maafw*.log")):
            return f"产物目录里有 maafw 日志（可能覆盖输入）：{resolved.parent}"
    except OSError:
        pass
    return None
