"""只读本地日志清点、任务索引与精确筛选；不将 framework_ret 当作业务完成。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from tools.logs.lib.formats import (
    LINE_RE, NODE_DONE_RE, NODE_EVENT_RE, TASKER_TASK_RE, TASK_END_RE, TASK_START_RE,
)

from tools.logs.lib.headers import parse_header
from tools._pipeline_state import interface_json_near, interface_version_mark
_TASK = re.compile(r'(?<![\w])(?:"task_id_?"\s*:\s*|task_id_?\s*=\s*)(\d+)(?![\w.])')

# 安装根下真正装日志的目录：MFA 是 `debug/` + `logs/`，MXU 是 `debug/`（无面板日志），
# agent 日志可能在 `debug/agent/` 或 `agent/debug/`。不给安装根时仍递归全部 `.log`。
_INSTALL_LOG_DIRS = ("debug", "logs", "agent/debug")


@dataclass(frozen=True)
class LogLine:
    line: int
    ts: datetime | None
    level: str | None
    pid: str | None
    text: str
    format: str = "unknown"
    client: str | None = None
    marker: str | None = None
    channel: str | None = None


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("必须是正整数")
    return number


def _nonnegative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("不能小于 0")
    return number


def _time(value: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?", value):
        raise argparse.ArgumentTypeError("须为完整本地 ISO 时间 YYYY-MM-DDTHH:MM:SS[.ffffff]，不带时区")
    try:
        return datetime.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _pid(value: str) -> str:
    if not re.fullmatch(r"Px\d+", value):
        raise argparse.ArgumentTypeError("进程格式须为 Px 后接数字")
    return value


def _dedupe_paths(paths: Iterable[Path]) -> list[Path]:
    found: dict[str, Path] = {}
    for path in paths:
        found.setdefault(str(path).casefold(), path)
    return sorted(found.values(), key=lambda path: str(path).casefold())


def _looks_like_install_root(path: Path) -> bool:
    """`<应用根>/debug/` 与至少一个同装标志（`logs/`、`interface.json`、`maafw/`、`resource/`）。

    只看目录名会把普通日志目录误当安装根；要求 `debug/` 加一个同装标志，既能认 MFA/MXU
    的发布包，也不会把 `D:/Downloads/logs` 这种单独目录当成安装根。
    """
    if not (path / "debug").is_dir():
        return False
    return (path / "interface.json").is_file() or any(
        (path / name).is_dir()
        for name in ("logs", "maafw", "resource")
    )


def _files(paths: Sequence[str]) -> list[Path]:
    candidates: list[Path] = []
    for text in paths:
        path = Path(text).expanduser().resolve(strict=True)
        if not path.is_dir():
            candidates.append(path)
            continue
        # 传安装根时只读装日志的目录：`rglob` 会把 WebView/cache 里的 `*.log` 也收进来
        # （实测 D:/MaaAshArms 根下 33 份，其中大部分是 EBWebView 缓存），真正的
        # `debug/maafw.log` 与 `logs/log-*.log` 反而被淹没。
        if _looks_like_install_root(path):
            directories = [
                path / name for name in _INSTALL_LOG_DIRS if (path / name).is_dir()
            ]
        else:
            directories = [path]
        for directory in directories:
            for candidate in directory.rglob("*.log"):
                if candidate.is_file():
                    candidates.append(candidate.resolve(strict=True))
    return _dedupe_paths(candidates)


def _iter_rows(texts: Iterable[str], warnings: list[str],
               source: str | Path | None = None) -> Iterator[LogLine]:
    previous: datetime | None = None
    replacements = 0
    for number, raw in enumerate(texts, 1):
        text = raw.rstrip("\r\n")
        replacements += text.count("\ufffd")
        header = parse_header(text)
        if header.format != "unknown":
            previous = header.ts
        yield LogLine(number, previous, header.level, header.pid, text,
                      header.format, header.client, header.marker, header.channel)
    if replacements and source is not None:
        warnings.append(f"{source}: UTF-8 解码含 {replacements} 个替换字符（可能为原文字符）")


def _lines(path: Path, warnings: list[str]) -> list[LogLine]:
    with path.open(encoding="utf-8-sig", errors="replace") as handle:
        return list(_iter_rows(handle, warnings, path))


def _stamp(value: datetime | None) -> str | None:
    return value.isoformat(timespec="milliseconds") if value else None


def _task_ids(text: str) -> set[int]:
    return {int(match.group(1)) for match in _TASK.finditer(text)}


def _compile_node(node: str | None) -> re.Pattern[str] | None:
    return re.compile(r"(?<![\w])" + re.escape(node) + r"(?![\w])") if node else None


def _matches(row: LogLine, args: argparse.Namespace,
             node_re: re.Pattern[str] | None = None) -> bool:
    if args.t_from and (row.ts is None or row.ts < args.t_from):
        return False
    if args.t_to and (row.ts is None or row.ts > args.t_to):
        return False
    if args.pid and row.pid != args.pid:
        return False
    if args.task_id is not None and ("task_id" not in row.text
                                     or args.task_id not in _task_ids(row.text)):
        return False
    if args.contains is not None and args.contains not in row.text:
        return False
    if args.level and row.level not in args.level:
        return False
    if args.node:
        if args.node not in row.text:
            return False
        pattern = node_re if node_re is not None else _compile_node(args.node)
        if pattern is None or not pattern.search(row.text):
            return False
    return True


def _excerpt(row: LogLine, max_chars: int) -> dict[str, Any]:
    return {"line": row.line, "text": row.text[:max_chars], "truncated": len(row.text) > max_chars}


def _context_excerpts(rows: list[LogLine], index: int, row: LogLine,
                      max_chars: int, context: int) -> list[dict[str, Any]]:
    if context <= 0:
        return []
    nearby = rows[max(0, index - context):index + 1 + context]
    return [_excerpt(candidate, max_chars) for candidate in nearby if candidate.line != row.line]


def _inventory_stats(texts: Iterable[str], warnings: list[str],
                     source: str | Path | None = None) -> dict[str, Any]:
    formats: Counter[str] = Counter()
    levels: Counter[str] = Counter()
    client_evidence: dict[str, tuple[int, str | None]] = {}
    previous: datetime | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    replacements = 0
    line_count = 0
    for number, raw in enumerate(texts, 1):
        line_count = number
        text = raw.rstrip("\r\n")
        replacements += text.count("\ufffd")
        header = parse_header(text)
        if header.format != "unknown":
            previous = header.ts
        formats[header.format] += 1
        if header.level:
            levels[header.level] += 1
        if previous is not None:
            if first_ts is None:
                first_ts = previous
            last_ts = previous
        if header.client and header.client not in client_evidence:
            client_evidence[header.client] = (number, header.marker)
    if replacements and source is not None:
        warnings.append(f"{source}: UTF-8 解码含 {replacements} 个替换字符（可能为原文字符）")
    clients = sorted(client_evidence)
    return {
        "formats": dict(sorted(formats.items())),
        "client": clients[0] if len(clients) == 1 else "mixed" if clients else "unknown",
        "client_evidence": [
            {"client": client, "line": client_evidence[client][0], "marker": client_evidence[client][1]}
            for client in clients
        ],
        "line_count": line_count,
        "first_ts": _stamp(first_ts),
        "last_ts": _stamp(last_ts),
        "levels": dict(sorted(levels.items())),
    }


def _inventory(path: Path, warnings: list[str]) -> dict[str, Any]:
    with path.open(encoding="utf-8-sig", errors="replace") as handle:
        stats = _inventory_stats(handle, warnings, path)
    mark = interface_version_mark(path)
    interface = None
    if mark is not None:
        candidate = interface_json_near(path)
        interface = {
            "path": str(candidate) if candidate is not None else None,
            "version": mark[1],
            "mtime": _stamp(mark[0]),
        }
    return {
        "formats": stats["formats"],
        "client": stats["client"],
        "client_evidence": stats["client_evidence"],
        "path": str(path), "size": path.stat().st_size, "line_count": stats["line_count"],
        "first_ts": stats["first_ts"],
        "last_ts": stats["last_ts"],
        "levels": stats["levels"],
        "install_interface": interface,
        "image_directories": [str(path.parent / name) for name in ("vision", "on_error") if (path.parent / name).is_dir()],
    }


def _tasks(path: Path, rows: list[LogLine], args: argparse.Namespace, warnings: list[str]) -> list[dict[str, Any]]:
    """按任务实例建任务清单。

    同一 `(pid, task_id)` 可能被复用（重启后 task_id 从头分配）：每次开始单独建一条，
    结束配给最近的未关闭实例；同一次开始的旧式 `task start:` 与事件总线
    `Tasker.Task.Starting` 时间差 <= 1s 时合并，不再产生“重复开始”告警。
    """
    tasks: dict[tuple[str | None, int], list[dict[str, Any]]] = {}

    def new_item(pid: str | None, tid: int) -> dict[str, Any]:
        return {
            "source": str(path), "pid": pid, "task_id": tid, "entry": None,
            "start": None, "end": None, "framework_ret": None,
            "node_done_count": 0, "source_lines": [], "source_lines_truncated": False,
            "first_ts": None, "last_ts": None,
            "_legacy_done": 0, "_event_done": 0,
        }

    def touch(item: dict[str, Any], line_number: int, stamp: str | None) -> None:
        if len(item["source_lines"]) < 20:
            item["source_lines"].append(line_number)
        else:
            item["source_lines"][-1] = line_number
            item["source_lines_truncated"] = True
        if stamp is not None:
            item["first_ts"] = item["first_ts"] or stamp
            item["last_ts"] = stamp

    def same_moment(left: str | None, right: str | None) -> bool:
        if not left or not right:
            return False
        delta = datetime.fromisoformat(left) - datetime.fromisoformat(right)
        return abs(delta.total_seconds()) <= 1.0

    for row in rows:
        framework = LINE_RE.match(row.text)
        if framework is None:
            continue
        message = framework.group("msg")
        tasker = TASKER_TASK_RE.search(message)
        node_event = NODE_EVENT_RE.search(message)
        start = end = done = None
        if tasker is not None:
            payload = tasker.group("details")
            kind = tasker.group("kind")
        elif node_event is not None:
            payload = node_event.group("details")
            kind = ""
        else:
            start = TASK_START_RE.search(message)
            end = TASK_END_RE.search(message)
            done = NODE_DONE_RE.search(message)
            match = start or end or done
            if match is None:
                continue
            payload = match.group(1)
            kind = ""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            warnings.append(f"{path}:{row.line}: 任务记录 JSON 无法解析")
            continue
        if not isinstance(data, dict):
            continue
        tid = int(done.group(2)) if done else data.get("task_id")
        if type(tid) is not int:
            continue
        if args.task_id is not None and tid != args.task_id or args.pid and row.pid != args.pid:
            continue
        instances = tasks.setdefault((row.pid, tid), [])
        stamp = _stamp(row.ts)

        is_start = start is not None or kind == "Starting"
        is_end = end is not None or kind in ("Succeeded", "Failed")
        if is_start:
            previous = instances[-1] if instances else None
            if (
                previous is not None
                and previous["end"] is None
                and same_moment(previous["start"], stamp)
            ):
                # 同一时刻的两个通道写的是同一次开始，只并入来源行。
                if data.get("entry") and not previous["entry"]:
                    previous["entry"] = data["entry"]
                touch(previous, row.line, stamp)
                continue
            item = new_item(row.pid, tid)
            item["entry"] = data.get("entry")
            item["start"] = stamp
            touch(item, row.line, stamp)
            instances.append(item)
            continue
        if is_end:
            duplicate = next(
                (item for item in reversed(instances) if same_moment(item["end"], stamp)),
                None,
            )
            if duplicate is not None:
                # 旧式 task end 与事件总线 Tasker.Task.Succeeded/Failed 是同一次结束。
                touch(duplicate, row.line, stamp)
                continue
            target = next((item for item in reversed(instances) if item["end"] is None), None)
            if target is None:
                target = new_item(row.pid, tid)
                instances.append(target)
            if data.get("entry"):
                target["entry"] = target["entry"] or data["entry"]
            target["end"] = stamp
            if end is not None:
                target["framework_ret"] = {"true": True, "false": False}.get(end.group(2))
            else:
                target["framework_ret"] = kind == "Succeeded"
            touch(target, row.line, stamp)
            continue

        # node done / Node.PipelineNode.Succeeded|Failed：归当前未关闭的实例；
        # 没有开始行（截断）时退回最近一条。旧式有 node-done 时优先用它，
        # 同版本的日志两种记录都有，不能相加。
        target = next((item for item in reversed(instances) if item["end"] is None), None)
        if target is None:
            target = instances[-1] if instances else None
        if target is None:
            target = new_item(row.pid, tid)
            instances.append(target)
        if done is not None:
            target["_legacy_done"] += 1
        else:
            target["_event_done"] += 1
        touch(target, row.line, stamp)

    result = []
    for instances in tasks.values():
        for item in instances:
            legacy_done = item.pop("_legacy_done")
            event_done = item.pop("_event_done")
            item["node_done_count"] = legacy_done or event_done
            lo = datetime.fromisoformat(item["first_ts"]) if item["first_ts"] else None
            hi = datetime.fromisoformat(item["last_ts"]) if item["last_ts"] else None
            if args.t_from and (hi is None or hi < args.t_from):
                continue
            if args.t_to and (lo is None or lo > args.t_to):
                continue
            result.append(item)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """输出 schema_version=1 JSON；参数/路径/读文件错误由 argparse 返回 2。"""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("paths", nargs="+", help="日志文件或递归查找 *.log 的目录，重叠路径去重")
    parser.add_argument("--view", choices=("inventory", "tasks", "search"), default="inventory")
    parser.add_argument("--task-id", type=_nonnegative)
    parser.add_argument("--pid", type=_pid)
    parser.add_argument("--node", help="精确节点 token，不做子串匹配")
    parser.add_argument("--contains", help="大小写敏感的字面子串")
    parser.add_argument("--level", action="append", type=str.upper)
    parser.add_argument("--from", dest="t_from", type=_time)
    parser.add_argument("--to", dest="t_to", type=_time)
    parser.add_argument("--limit", type=_positive, default=50)
    parser.add_argument("--offset", type=_nonnegative, default=0)
    parser.add_argument("--context", type=_nonnegative, default=0)
    parser.add_argument("--max-chars", type=_positive, default=2000)
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments)
    explicit = {text.split("=", 1)[0] for text in arguments if text.startswith("--")}
    unsupported = {"--contains", "--node", "--level", "--context", "--max-chars"}
    if args.view == "inventory":
        unsupported |= {"--task-id", "--pid", "--from", "--to"}
    if args.view != "search" and explicit & unsupported:
        parser.error(f"{args.view} 视图不支持：" + ", ".join(sorted(explicit & unsupported)))
    if args.t_from and args.t_to and args.t_from > args.t_to:
        parser.error("--from 不得晚于 --to")
    warnings: list[str] = []
    items: list[dict[str, Any]] = []
    search_total = 0
    node_re = _compile_node(args.node)
    try:
        files = _files(args.paths)
        for text in args.paths:
            path = Path(text).expanduser()
            if path.is_dir() and (path / "interface.json").is_file() and not (
                path / "debug"
            ).is_dir():
                warnings.append(
                    f"{path}: 这是 MXU 安装根，但日志不在根下；macOS 的日志在 "
                    "~/Library/Application Support/MXU/debug，请把这个 debug 目录传给 inspect"
                )
        for path in files:
            if args.view == "inventory":
                items.append(_inventory(path, warnings))
                continue
            rows = _lines(path, warnings)
            if args.view == "tasks":
                items.extend(_tasks(path, rows, args, warnings))
            else:
                for index, row in enumerate(rows):
                    if not _matches(row, args, node_re):
                        continue
                    position = search_total
                    search_total += 1
                    if not args.offset <= position < args.offset + args.limit:
                        continue
                    item = {"path": str(path), "ts": _stamp(row.ts), "level": row.level,
                            "pid": row.pid, "format": row.format, "client": row.client,
                            "channel": row.channel, **_excerpt(row, args.max_chars)}
                    item["context"] = _context_excerpts(
                        rows, index, row, args.max_chars, args.context)
                    items.append(item)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    total = search_total if args.view == "search" else len(items)
    page = items if args.view == "search" else items[args.offset:args.offset + args.limit]
    output = {"schema_version": 1, "view": args.view, "total": total, "offset": args.offset,
              "limit": args.limit, "has_more": args.offset + args.limit < total,
              "items": page, "warnings": warnings}
    # Preserve test StringIO streams; configure real Windows redirected output as UTF-8.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
