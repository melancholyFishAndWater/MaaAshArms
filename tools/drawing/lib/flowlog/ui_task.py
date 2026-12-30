"""界面任务名：`assets/interface.json` 的 `label / name / entry` → 图上文字。

图左上角要让人一眼看出"这是界面上的哪个任务"，而日志与遥测里记的是
`TaskEntrust` / `Entrust` 这类代码侧名字。这里做一层换算：

* 入口 / 名称 / 面板 label 都能对上（不区分大小写）；
* 对不上时原样返回（自定义任务、临时覆写的任务不该被猜）；
* 读不到 `interface.json`（打包外的裸运行）时同样原样返回，不阻断绘图。

`latest` 的任务名匹配也读同一张表，两边口径必须一致。
"""

from __future__ import annotations


import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from .paths import REPO_ROOT

if TYPE_CHECKING:
    from .model import ParsedLog
    from .render import FlowOptions


@dataclass(frozen=True)
class InterfaceTask:
    """`interface.json` 的一个任务条目（只取绘图用得到的三个名字）。"""

    entry: str
    name: str
    label: str


@lru_cache(maxsize=1)
def interface_tasks() -> tuple[InterfaceTask, ...]:
    """读 `assets/interface.json` 的任务表；读不到返回空表（退化成原样返回 token）。"""
    path = Path(REPO_ROOT) / "assets" / "interface.json"
    try:
        from tools._pipeline_state import strip_jsonc

        data = json.loads(strip_jsonc(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ImportError):
        return ()
    rows: list[InterfaceTask] = []
    for task in data.get("task") or []:
        if not isinstance(task, dict):
            continue
        entry = str(task.get("entry") or "").strip()
        if not entry:
            continue
        rows.append(
            InterfaceTask(
                entry=entry,
                name=str(task.get("name") or "").strip(),
                label=str(task.get("label") or "").strip(),
            )
        )
    return tuple(rows)


def resolve(token: str) -> InterfaceTask | None:
    """按 `entry` / `name` / `label`（不区分大小写）精确找一个任务；找不到返回 None。"""
    needle = str(token or "").strip().casefold()
    if not needle:
        return None
    for row in interface_tasks():
        for cand in (row.entry, row.name, row.label):
            if cand and cand.casefold() == needle:
                return row
    return None


def display_token(token: str) -> str:
    """token → `label（entry）`；认不出的任务原样返回，不留空。"""
    text = str(token or "").strip()
    if not text:
        return ""
    row = resolve(text)
    if row is None:
        return text
    if row.label and row.label != row.entry:
        return f"{row.label}（{row.entry}）"
    return row.label or row.entry


def describe_tokens(tokens: Iterable[str], limit: int = 3) -> str:
    """一串任务 → `委派（TaskEntrust）、维修会（TaskMaintenance）`；去重、最多列 `limit` 个。"""
    shown: list[str] = []
    for token in tokens:
        text = display_token(token)
        if text and text not in shown:
            shown.append(text)
    if not shown:
        return ""
    if len(shown) <= limit:
        return "、".join(shown)
    return "、".join(shown[:limit]) + f" 等 {len(shown)} 个"


def header_ui_text(parsed: ParsedLog, opts: FlowOptions) -> str:
    """图左上角标题里的界面任务文字；判不出来返回空串（标题退回问题号 / 日志名）。

    来源优先级：

    1. `opts.ui_task`——调用方给的提示（遥测卡标题里的任务名 / 证据包认出的任务名 / 命令行任务入口）；
    2. 日志自己的 `task start` / `task end`，按 `--task-id` 与 `--pid` 过滤后去重。
    """
    hint = str(getattr(opts, "ui_task", "") or "").strip()
    if hint:
        return display_token(hint)

    tokens: list[str] = []

    def add(entry: str, tid: int | None, px: str) -> None:
        if opts.task_id is not None and tid is not None and tid != opts.task_id:
            return
        if opts.px and px != opts.px:
            return
        text = str(entry or "").strip()
        if text and text not in tokens:
            tokens.append(text)

    for _ts, entry, tid, _hash, px in parsed.tasks:
        add(entry, tid, px)
    for _ts, entry, tid, _ret, px in parsed.task_ends:
        add(entry, tid, px)
    return describe_tokens(tokens)

