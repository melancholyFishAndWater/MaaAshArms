"""按日志头解析格式；客户端身份只采用明确的生产者标志，不按文件名猜测。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from tools.logs.lib.formats import LINE_RE

_TIME = r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?"
_BRACKET = re.compile(rf"^\[(?P<ts>{_TIME})\]\[(?P<level>[A-Z]+)\]")
_FRONTEND = re.compile(rf"^(?P<ts>{_TIME})\s+(?P<level>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL)\s+\[(?P<module>[^\]]+)\]\s*")
_CAPTURE = re.compile(
    rf"^(?P<ts>{_TIME})\s+\[(?P<channel>stdout|stderr)\]\s*"
    r"(?:(?P<level>trace|debug|info|success|warn|warning|err|error|critical|fatal):)?",
    re.IGNORECASE,
)
_AGENT_FILE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+\|\s+"
    r"(?P<level>[A-Z]+)\s+\|\s+(?P<logger>[^|]+?)\s+\|\s?"
)
_TARGET = re.compile(r"\[(?P<module>[^\]]+)\]")
_MXU = re.compile(r"mxu(?:_lib)?(?:::[A-Za-z_][A-Za-z_0-9]*)*")
_PID = re.compile(r"\[(Px\d+)\]")
_TAIL_PID = re.compile(r"\s\(pid=(\d+)\)$")
_MFA_EXIT = re.compile(r"(?:\[cfg=[^\]]+\]\s*)?当前 MFA 进程即将退出。$")


@dataclass(frozen=True)
class Header:
    ts: datetime | None
    level: str | None
    pid: str | None
    format: str
    client: str | None = None
    marker: str | None = None
    channel: str | None = None


def parse_header(text: str) -> Header:
    """通用格式不证明 GUI 身份；无显式标志时 client 保持空值。"""
    bracket = _BRACKET.match(text)
    front = _FRONTEND.match(text)
    capture = _CAPTURE.match(text)
    agent_file = _AGENT_FILE.match(text)
    match = bracket or front or capture or agent_file
    if match is None:
        return Header(None, None, None, "unknown")
    try:
        ts_text = match.group("ts").replace(",", ".")
        ts = datetime.fromisoformat(ts_text)
    except ValueError:
        ts = None
    level = match.groupdict().get("level")
    level = level.upper() if level else None
    pid = None
    client = None
    marker = None
    channel = capture.group("channel").lower() if capture else None
    if bracket:
        fmt = "bracketed"
        process = _PID.match(text, bracket.end())
        pid = process.group(1) if process else None
        target = _TARGET.match(text, bracket.end())
        if LINE_RE.match(text):
            fmt = "maafw_native"
        elif target and _MXU.fullmatch(target.group("module")):
            fmt, client = "rust_target", "MXU"
            marker = target.group(0)
            tail = _TAIL_PID.search(text)
            pid = "Px" + tail.group(1) if tail else None
        elif _MFA_EXIT.fullmatch(text[bracket.end():].strip()):
            client, marker = "MFA", "当前 MFA 进程即将退出。"
    elif front:
        fmt = "frontend"
    elif capture:
        fmt = "agent_capture"
    else:
        fmt = "agent_file"
    return Header(ts, level, pid, fmt, client, marker, channel)
