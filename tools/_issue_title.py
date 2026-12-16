"""遥测 issue 标题的统一解析（纯函数，只依赖 `re`）。

Sentry issue 标题有四种本仓库认得的格式，两个工具（sentry 遥测库与 drawing 证据包）必须用
**同一份**解析，否则会出现「卡片 label 带 ` (recognition)`、证据包 label 剥掉了」这种同一标题
被判成不同 identity 的问题。解析不出本项目任务标题的（`System.Net…`、`MaaFramework.Binding…`）
返回 `("", "", "")`，由调用方决定怎么兜底。

标题格式：
1. `Maa task failed: <task> at <node> (<stage>)` → `(task, node, stage)`
2. `Maa task failed: <task> (<node>/<stage>)` → `(task, node, stage)`（旧格式）
3. `Maa task failed: <task> (<stage>)` → `(task, "", stage)`
4. `Maa task failed: <task>` → `(task, "", "")`
5. 其它 → `("", "", "")`
"""

from __future__ import annotations

import re

_PREFIX = r"^Maa\s+task\s+failed\s*:\s*"
# 1) 新格式：`Maa task failed: Friend at TaskFriend (recognition)`
_AT_NODE_RE = re.compile(
    _PREFIX + r"(?P<task>.+?)\s+at\s+(?P<node>[^\s()]+)\s*\((?P<stage>[^()]+)\)\s*$",
    re.IGNORECASE,
)
# 2) 旧格式：`Maa task failed: Entrust (EntrustBranchChapter/recognition)`
_NODE_STAGE_RE = re.compile(
    _PREFIX + r"(?P<task>.+?)\s*\((?P<node>[^/()]+)/(?P<stage>[^()]+)\)\s*$",
    re.IGNORECASE,
)
# 3) 只有阶段：`Maa task failed: Escort (recognition)`
_STAGE_RE = re.compile(
    _PREFIX + r"(?P<task>.+?)\s*\((?P<stage>[^()/]+)\)\s*$",
    re.IGNORECASE,
)
# 4) 纯任务名：`Maa task failed: Replays`
_TASK_RE = re.compile(_PREFIX + r"(?P<task>.+?)\s*$", re.IGNORECASE)


def parse_task_title(title: str) -> tuple[str, str, str]:
    """把 issue 标题拆成 `(task, node, stage)`；非本项目的 Maa 任务标题返回空三元组。

    返回的每个字段都去掉首尾空白。`Maa task failed: Escort (recognition)` 这类只有阶段的
    标题，`node` 留空——调用方拿 `stage` 做匹配，不要把整个括号内容误当节点名。
    """
    text = str(title or "").strip()
    if not text:
        return "", "", ""
    match = _AT_NODE_RE.match(text)
    if match:
        return (
            match.group("task").strip(),
            match.group("node").strip(),
            match.group("stage").strip(),
        )
    match = _NODE_STAGE_RE.match(text)
    if match:
        return (
            match.group("task").strip(),
            match.group("node").strip(),
            match.group("stage").strip(),
        )
    match = _STAGE_RE.match(text)
    if match:
        return match.group("task").strip(), "", match.group("stage").strip()
    match = _TASK_RE.match(text)
    if match:
        return match.group("task").strip(), "", ""
    return "", "", ""
