"""产物路径保护：`rounds` / `waits` 的 `--json` 等产物不能覆盖输入，也不能写 `debug/`。

两个子命令都只读分析日志；把分析结果写回日志所在目录会截断下一次分析要读的文件。
`waits` 原先自带这份判断，`rounds` 没有，这里统一成一份，参数与退出码由调用方决定。
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_LOG_DIR = Path(__file__).resolve().parents[3] / "debug"


def output_error(target: str, inputs: list[Path]) -> str | None:
    """产物路径保护：不写 `debug/`、不覆盖输入日志。"""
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
    for path in inputs:
        try:
            if path.resolve() == resolved:
                return f"产物路径与输入日志相同：{path}"
        except OSError:
            continue
    return None
