"""trace logs → maafw.log：取行、去重；trace 为空时按事件反查 Sentry Logs 拼回日志块。

还负责按失败标记提节点名、从附件名解析 run/task id。纯数据处理不直接发请求：
`fetch_log_lines` / `fetch_event_log_rows` 经 `report_common` 调 CLI，由调用方触发。
"""

from __future__ import annotations

import re

from .constants import ATTACHMENT_NAME_RE
from .constants import MARKER_RES
from .constants import MAX_LOG_LIMIT
from collections.abc import Sequence
from typing import Any
from .. import report_common

def fetch_log_lines(
    sentry: str,
    target: str,
    trace_id: str,
    *,
    limit: int,
    sort: str,
    verbose: bool,
    timeout: float,
) -> tuple[list[str], bool]:
    """取这次运行的日志行；返回 (行, 是否还有更多)。

    `--limit` 上限 1000 且没有游标：超过就只能拿一段。默认 `--sort newest`——失败发生在运行末尾，
    取最新那段才有失败现场；取 `oldest` 会拿到运行开头，失败窗口直接落在截断之外。
    """
    if not 1 <= limit <= MAX_LOG_LIMIT:
        raise ValueError(
            f"--log-limit 必须在 1~{MAX_LOG_LIMIT} 之间（Sentry CLI 自己限死的）。"
        )
    payload = report_common.run_sentry_json_value(
        sentry,
        [
            "trace",
            "logs",
            f"{target}/{trace_id}",
            "--json",
            "--limit",
            str(limit),
            "--sort",
            sort,
        ],
        verbose=verbose,
        timeout_seconds=timeout,
    )
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("sentry trace logs 返回的 JSON 里没有 data 列表。")
    lines: list[str] = []
    for row in rows:
        message = str((row or {}).get("message") or "")
        lines.extend(message.splitlines())
    return lines, bool(payload.get("has_more"))


# Sentry Explore 查询自定义数字属性要用带类型后缀的键（`sentry attribute list` 列出的就是它）；
# 个别 CLI 版本也接受裸名，读取时一并容忍。
_CHUNK_INDEX_KEYS = ("tags[log.chunk_index,number]", "log.chunk_index")
_CHUNK_COUNT_KEYS = ("tags[log.chunk_count,number]", "log.chunk_count")
EVENT_LOG_PERIOD = "30d"


def event_log_query_id(event_id: str) -> str | None:
    """失败事件 ID 归一成 Sentry Logs 属性 `sentry.event_id` 的 UUID 形式（8-4-4-4-12）。

    事件本体里是 32 位十六进制；诊断日志记录写进去的是带连字符的小写 UUID
    （实测 PYTHON-6V：336384aa-4236-4de9-bfe1-24f26341a6db）。
    """
    compact = str(event_id or "").strip().lower().replace("-", "")
    if len(compact) != 32 or any(ch not in "0123456789abcdef" for ch in compact):
        return None
    return (
        f"{compact[:8]}-{compact[8:12]}-{compact[12:16]}-"
        f"{compact[16:20]}-{compact[20:]}"
    )


def _chunk_value(row: dict[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in row and row[name] is not None:
            return row[name]
    return None


def _int_value(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def fetch_event_log_rows(
    sentry: str,
    target: str,
    event_id: str,
    *,
    limit: int,
    verbose: bool,
    timeout: float,
) -> tuple[list[dict[str, Any]], bool]:
    """按失败事件反查 Sentry Logs，返回 (记录列表, 是否还有更多)。

    为什么需要这一路：MXU 2.12.3 把任务失败日志写成 Sentry Logs 记录（带 `sentry.event_id` /
    `run.id` / `log.chunk_index`），但记录的 `trace` 不在失败事件那条 trace 上，所以
    `sentry trace logs <trace>` 返回 0 行（实测 PYTHON-6V / PYTHON-6T）。`explore --dataset logs`
    按 `sentry.event_id` 可以取回；每条记录是日志的一段，按 `diagnostic.source` + `log.chunk_index`
    拼回正文（见 `rebuild_log_chunks`）。
    """
    query_id = event_log_query_id(event_id)
    if query_id is None:
        return [], False
    payload = report_common.run_sentry_json_value(
        sentry,
        [
            "explore",
            target,
            "--dataset",
            "logs",
            "--query",
            f"sentry.event_id:{query_id}",
            "--field",
            "sentry.item_id",
            "--field",
            "message",
            "--field",
            "diagnostic.source",
            "--field",
            "diagnostic.kind",
            "--field",
            "tags[log.chunk_index,number]",
            "--field",
            "tags[log.chunk_count,number]",
            "--field",
            "tags[log.raw_bytes,number]",
            "--sort",
            "timestamp",
            "--limit",
            str(max(1, limit)),
            "--period",
            EVENT_LOG_PERIOD,
            "--fresh",
            "--json",
        ],
        verbose=verbose,
        timeout_seconds=timeout,
    )
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("sentry explore --dataset logs 返回的 JSON 里没有 data 列表。")
    return [row for row in rows if isinstance(row, dict)], bool(payload.get("hasMore"))


def rebuild_log_chunks(
    rows: Sequence[dict[str, Any]],
    names: Sequence[str] = ("maafw.log", "maa.log"),
) -> dict[str, Any]:
    """把 Sentry Logs 记录按 `(diagnostic.source, log.chunk_index)` 拼回每个日志文件的正文。

    - 按 `sentry.item_id` 去重（Explore 分页/同页重复会回同一条，实测 181 行里 20 条重复）；
      同一 source 的同 index 也只留第一条。
    - 同一文件按 chunk_index 升序直接相接（每块正文是原日志的连续切片，块内已含换行）。
    - `missing` 记录缺块下标；拼出的正文在缺块处会断行，但其余 Line 仍可被解析器读出。
    - 主日志只认 `names` 里跟 diagnostic.source 完全相同的文件（`agent/maafw.log` 是 agent 日志，
      不冒充 `debug/maafw.log`）。
    """
    seen_ids: set[str] = set()
    totals: dict[str, int] = {}
    chunks: dict[str, dict[int, str]] = {}
    duplicates = 0
    for row in rows:
        item_id = str(row.get("sentry.item_id") or "")
        if item_id:
            if item_id in seen_ids:
                duplicates += 1
                continue
            seen_ids.add(item_id)
        source = str(row.get("diagnostic.source") or "").strip().replace("\\", "/")
        while source.startswith("./"):
            source = source[2:]
        index = _int_value(_chunk_value(row, _CHUNK_INDEX_KEYS))
        message = row.get("message")
        if not source or index is None or not isinstance(message, str) or not message:
            continue
        by_index = chunks.setdefault(source, {})
        if index in by_index:
            duplicates += 1
            continue
        by_index[index] = message
        count = _int_value(_chunk_value(row, _CHUNK_COUNT_KEYS))
        if count is not None and count > totals.get(source, 0):
            totals[source] = count

    sources: dict[str, dict[str, Any]] = {}
    for source in sorted(chunks):
        by_index = chunks[source]
        total = max(totals.get(source, 0), max(by_index) + 1)
        missing = [i for i in range(total) if i not in by_index]
        text = "".join(by_index[i] for i in sorted(by_index))
        sources[source] = {
            "text": text,
            "chunks": len(by_index),
            "total": total,
            "missing": missing,
        }
    main_source = next((name for name in names if name in sources), None)
    return {
        "main_source": main_source,
        "main_text": sources[main_source]["text"] if main_source else "",
        "sources": sources,
        "records": len(rows),
        "chunks_used": sum(info["chunks"] for info in sources.values()),
        "duplicates": duplicates,
    }


def safe_members(names: Sequence[str]) -> list[str]:
    """挑出可以安全解包的成员名：丢掉绝对路径与含 `..` 的（zip slip）。"""
    safe: list[str] = []
    for raw in names:
        name = raw.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            continue
        if any(part == ".." for part in name.split("/")):
            continue
        safe.append(name)
    return safe


def parse_task_id(attachment_name: str) -> int | None:
    """从附件名里抠出 task_id（`<mfa|maafwapp|mxu>-task-failure-<run>-<task>-screenshots.zip`）。

    run 段可能是 32 位无连字符 hex（`mfa-` 前缀），也可能是带连字符的 UUID
    （`maafwapp-` 前缀，MaaFwApp 0.2.3-alpha.112 起；`mxu-` 前缀，MXU 2.12.3 起）；三种前缀都要认。
    """
    match = ATTACHMENT_NAME_RE.match(attachment_name.strip())
    return int(match.group(2)) if match else None


def parse_run_id(attachment_name: str) -> str | None:
    """从附件名里抠出 run_id（`<mfa|maafwapp|mxu>-task-failure-<run>-<task>-screenshots.zip`）。

    run 段可能是 32 位无连字符 hex（`mfa-` 前缀），也可能是带连字符的 UUID
    （`maafwapp-` / `mxu-` 前缀）；认不出就被调用方当"不是现场图"丢掉，所以三种都要认。
    run_id 是"哪次运行"的现场图。一个 issue 常有多次失败、各一份图，按 run_id 分目录落盘，
    多次失败的现场图才不会互相覆盖，也不会只剩最旧的那一份。
    """
    match = ATTACHMENT_NAME_RE.match(attachment_name.strip())
    return match.group(1).lower() if match else None


def dedupe_lines(lines: Sequence[str]) -> tuple[list[str], int]:
    """去掉逐字节相同的行，返回 (去重后的行, 丢掉几条)。

    重复来自 MFA 续写日志时的 64 KB 前缀重叠，不是两次真的事件；不去重会把图上的未命中次数灌水。
    """
    seen: set[str] = set()
    kept: list[str] = []
    for line in lines:
        if line in seen:
            continue
        seen.add(line)
        kept.append(line)
    return kept, len(lines) - len(kept)


def marker_lines(lines: Sequence[str], limit: int = 8) -> list[str]:
    """日志里的失败标记（超时节点名、invalid node id 的节点名…），给报告用。"""
    found: list[str] = []
    for line in lines:
        for pattern in MARKER_RES:
            match = pattern.search(line)
            if match:
                stamp = line[1:24] if line.startswith("[") else ""
                found.append(f"{stamp} {match.group(1)}".strip())
                break
        if len(found) >= limit:
            break
    return found
