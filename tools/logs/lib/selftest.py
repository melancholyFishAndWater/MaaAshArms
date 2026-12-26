"""tools/logs 纯逻辑自检：不读真实日志、不写文件，只跑固定输入的断言。

覆盖日志头格式、时间续行、任务 start/end/done、``_TASK`` 数值精确匹配、
节点 token 精确匹配、inventory 统计口径与输入路径去重。
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from tools.logs.lib.headers import parse_header
from tools.logs.lib.inspect import (
    LogLine,
    _compile_node,
    _context_excerpts,
    _dedupe_paths,
    _inventory_stats,
    _iter_rows,
    _matches,
    _task_ids,
    _tasks,
)

_NATIVE = "[2026-11-16 20:00:00.000][INF][Px1][Tx1][Tasker.cpp][L1][run] "


def _args(**overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "t_from": None, "t_to": None, "pid": None, "task_id": None,
        "node": None, "contains": None, "level": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _rows(texts: Sequence[str]) -> list[LogLine]:
    warnings: list[str] = []
    return list(_iter_rows(texts, warnings, None))


def run_selftest() -> int:
    checks: list[tuple[str, bool]] = []

    def check(name: str, condition: bool) -> None:
        checks.append((name, condition))

    native = parse_header(_NATIVE.replace("run] ", "run] task start"))
    check("原生格式识别", native.format == "maafw_native" and native.level == "INF"
          and native.pid == "Px1" and native.ts is not None)
    rust = parse_header("[2026-12-11 08:11:22][INFO][mxu_lib::commands::maa_core] 启动 (pid=11632)")
    check("MXU rust_target 识别", rust.format == "rust_target" and rust.client == "MXU"
          and rust.pid == "Px11632" and rust.marker == "[mxu_lib::commands::maa_core]")
    front = parse_header("2026-12-11 08:11:28 INFO  [App] 加载成功")
    check("前端格式识别", front.format == "frontend" and front.level == "INFO"
          and front.ts is not None)
    bracket = parse_header("[2026-12-11 08:11:22][INF] plain")
    check("方括号格式识别", bracket.format == "bracketed" and bracket.level == "INF"
          and bracket.pid is None)
    capture = parse_header("2026-12-11 08:31:17 [stdout] warn:提示")
    check("agent_capture 识别", capture.format == "agent_capture"
          and capture.channel == "stdout" and capture.level == "WARN")
    for prefix, level in (("err", "ERR"), ("success", "SUCCESS"), ("critical", "CRITICAL")):
        row = parse_header(f"2026-12-11 08:31:17 [stdout] {prefix}:提示")
        check(f"agent_capture {prefix} 等级", row.format == "agent_capture"
              and row.level == level and row.channel == "stdout")
    agent_file = parse_header(
        "2026-12-14 16:07:01,944 | ERROR    | maasharms:ferror:131 | msg"
    )
    check("agent.log 文本格式识别", agent_file.format == "agent_file"
          and agent_file.level == "ERROR" and agent_file.ts is not None
          and agent_file.pid is None and agent_file.client is None)
    agent_cont = _rows([
        "2026-12-14 16:07:01,944 | WARNING  | maasharms:test:1 | first",
        "Traceback detail",
    ])
    check("agent.log 续行继承时间", agent_cont[1].ts == agent_cont[0].ts
          and agent_cont[1].level is None and agent_cont[1].format == "unknown")
    unknown = parse_header("continuation line")
    check("未知格式全空", unknown.format == "unknown" and unknown.ts is None
          and unknown.level is None and unknown.pid is None and unknown.client is None)
    mfa = parse_header("[2026-12-11 08:11:23][INF] [cfg=Default] 当前 MFA 进程即将退出。")
    check("MFA 退出标志", mfa.client == "MFA" and mfa.marker == "当前 MFA 进程即将退出。")
    broken = parse_header("[2026-13-40 99:99:99][INF] broken date")
    check("非法日期不继承", broken.format == "bracketed" and broken.ts is None)

    continued = _rows([
        _NATIVE + "first",
        "Traceback detail",
        "",
        "[2026-13-40 99:99:99][INF] broken date",
        "after broken date",
    ])
    check("时间续行继承", continued[1].ts == continued[0].ts and continued[2].ts == continued[0].ts)
    check("续行不继承级别与 PID", continued[1].level is None and continued[1].pid is None
          and continued[1].format == "unknown")
    check("非法日期清空续行", continued[4].ts is None)

    check("task_id 冒号匹配 7", _task_ids('"task_id": 7') == {7})
    check("task_id 不匹配 71", _task_ids('"task_id": 71') == {71})
    check("task_id 下划线键", _task_ids("task_id_=7") == {7})
    check("task_id 多值", _task_ids("task_id=7 task_id=71") == {7, 71})
    check("task_id 排除小数", _task_ids("task_id=7.5") == set())
    check("task_id 排除长标识符", _task_ids("mytask_id=7") == set())

    rows = _rows([_NATIVE + 'name":"Gift"', _NATIVE + 'name":"Gift2"'])
    gift = _args(node="Gift")
    check("节点 token 精确匹配", _matches(rows[0], gift, _compile_node("Gift")) is True)
    check("节点 token 不匹配 Gift2", _matches(rows[1], gift, _compile_node("Gift")) is False)
    check("contains 区分大小写", _matches(rows[0], _args(contains="gift")) is False
          and _matches(rows[0], _args(contains="Gift")) is True)
    check("pid 精确匹配", _matches(rows[0], _args(pid="Px1")) is True
          and _matches(rows[0], _args(pid="Px10")) is False)
    check("level 精确匹配", _matches(rows[0], _args(level=["INF"])) is True
          and _matches(rows[0], _args(level=["INFO"])) is False)

    task_rows = _rows([
        _NATIVE + 'task start: [cb_detail={"entry":"Demo","task_id":7}]',
        "[2026-11-16 20:00:01.000][INF][Px1][Tx1][Tasker.cpp][L1][run] "
        'PipelineTask node done [result={"name":"DemoNode","completed":true}] [task_id_=7]',
        "[2026-11-16 20:00:02.000][INF][Px1][Tx1][Tasker.cpp][L1][run] "
        'task end: [cb_detail={"entry":"Demo","task_id":7}] [ret=true]',
        "[2026-11-16 20:00:03.000][INF][Px1][Tx1][Tasker.cpp][L1][run] "
        'task start: [cb_detail={"entry":"Other","task_id":71}]',
    ])
    tasks = _tasks(Path("synthetic.log"), task_rows, _args(), [])
    demo = next((item for item in tasks if item["task_id"] == 7), None)
    check("任务 start/end/done 解析", demo is not None and demo["entry"] == "Demo"
          and demo["start"] == "2026-11-16T20:00:00.000"
          and demo["end"] == "2026-11-16T20:00:02.000"
          and demo["framework_ret"] is True and demo["node_done_count"] == 1)
    only_7 = _tasks(Path("synthetic.log"), task_rows, _args(task_id=7), [])
    check("任务 task_id 精确筛选", len(only_7) == 1 and only_7[0]["task_id"] == 7)

    inventory_warnings: list[str] = []
    stats = _inventory_stats([
        "[2026-11-16 20:00:00.000][INF][Px1][Tx1][Tasker.cpp][L1][run] first",
        "continuation",
        "[2026-11-16 20:00:02.000][DBG][Px1][Tx1][Tasker.cpp][L1][run] second",
        "[2026-12-11 08:11:22][INFO][mxu::startup] 启动 (pid=11632)",
        "2026-12-14 16:07:01,944 | WARNING  | maasharms:test:1 | third",
        "bad \ufffd",
    ], inventory_warnings, "synthetic.log")
    check("inventory 格式计数", stats["formats"] == {
        "agent_file": 1, "maafw_native": 2, "rust_target": 1, "unknown": 2})
    check("inventory 级别计数", stats["levels"] == {
        "DBG": 1, "INF": 1, "INFO": 1, "WARNING": 1})
    check("inventory 首末时间", stats["first_ts"] == "2026-11-16T20:00:00.000"
          and stats["last_ts"] == "2026-12-14T16:07:01.944")
    check("inventory 客户端证据", stats["client"] == "MXU"
          and stats["client_evidence"] == [{"client": "MXU", "line": 4, "marker": "[mxu::startup]"}])
    check("inventory 替换字符告警", inventory_warnings == [
        "synthetic.log: UTF-8 解码含 1 个替换字符（可能为原文字符）"])

    context_rows = _rows([_NATIVE + "first", _NATIVE + "second", _NATIVE + "third",
                          _NATIVE + "fourth", _NATIVE + "fifth"])
    check("context 首行边界", [item["line"] for item in _context_excerpts(
        context_rows, 0, context_rows[0], 2000, 2)] == [2, 3])
    check("context 末行边界", [item["line"] for item in _context_excerpts(
        context_rows, 4, context_rows[4], 2000, 2)] == [3, 4])
    check("context 0 为空", _context_excerpts(context_rows, 2, context_rows[2], 2000, 0) == [])
    check("context 中间双向", [item["line"] for item in _context_excerpts(
        context_rows, 2, context_rows[2], 2000, 1)] == [2, 4])

    deduped = _dedupe_paths([
        Path("C:/logs/b.log"), Path("c:/logs/A.LOG"), Path("C:/logs/a.log")])
    check("输入路径去重", len(deduped) == 2)
    check("输入路径稳定排序", str(deduped[0]).casefold().endswith("a.log"))

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'ok  ' if ok else 'FAIL'}  {name}")
    print(f"selftest: {len(checks) - len(failed)}/{len(checks)} 通过")
    return 0 if not failed else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="tools/logs 纯逻辑自检")
    parser.parse_args(argv)
    return run_selftest()


if __name__ == "__main__":
    raise SystemExit(main())
