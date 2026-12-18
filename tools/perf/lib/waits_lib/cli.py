"""`waits` 子命令：参数解析、日志发现与去重、逐文件扫描、报告落盘。

流程：discover → dedupe → 按时间排序 → 逐文件 scan（含目标候选挂载）→ 跨文件去重
→ 读当前 pipeline → build_analysis → 终端摘要 / JSON / Markdown / CSV。
"""

from __future__ import annotations

import argparse
import io
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

from tools._logging import configure_tool_logging
from tools.perf.lib.rounds_lib.scope import dedupe_logs, discover, log_span

from .config import load_pipeline, log_revision
from .consts import (
    ALL_PHASES,
    DEFAULT_LOG_DIR,
    DEFAULT_MIN_SAMPLES,
    DEFAULT_PIPELINE_DIR,
    LOG_GLOB,
    REPO_ROOT,
)
from .logs import DelayRecord, WindowRecord, attach_targets, dedupe_records, scan_file
from .report import build_payload, render_csv, render_markdown, render_text, write_json
from .selftest import run_selftest
from .stats import FileInfo, build_analysis

log = logging.getLogger("tools.perf.waits")


def parse_when(text: str) -> datetime:
    """`YYYY-MM-DD[ HH:MM[:SS]]` → datetime；只给日期时按当天 00:00。"""
    value = text.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"不认识的时刻：{text}（用 YYYY-MM-DD[ HH:MM[:SS]]）")


def parse_until(text: str) -> datetime:
    """同上；只给日期时取当天 23:59:59.999。"""
    value = text.strip()
    if len(value) == 10:
        return parse_when(value) + timedelta(days=1) - timedelta(milliseconds=1)
    return parse_when(value)


def is_agent_mirror(path: Path) -> bool:
    """`debug/agent/maafw.log` 是主日志的镜像，默认不当成独立样本。"""
    return any(part.lower() == "agent" for part in path.parts[:-1])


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


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="从 maafw.log 审计 wait_freezes 与 delay（只读建议，不改 pipeline）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "logs",
        nargs="*",
        help=f"日志文件、目录或通配（目录只收 {LOG_GLOB}，不含 agent/；不给则扫 debug/）",
    )
    parser.add_argument(
        "--pipeline-dir",
        default=str(DEFAULT_PIPELINE_DIR),
        help="当前 pipeline 目录，递归读等待配置（默认 assets/resource/pipeline）",
    )
    parser.add_argument(
        "--node",
        action="append",
        metavar="NAME",
        help="只看这些节点，可重复；不给则全部",
    )
    parser.add_argument(
        "--phase",
        action="append",
        choices=ALL_PHASES,
        help="只看这些相位，可重复：pre / post / repeat / pre_delay / post_delay / repeat_delay",
    )
    parser.add_argument(
        "--min-samples",
        type=int,
        default=DEFAULT_MIN_SAMPLES,
        help=f"每组的窗口 / 睡眠样本下限，不够输出 insufficient（默认 {DEFAULT_MIN_SAMPLES}）",
    )
    parser.add_argument("--since", type=parse_when, default=None, metavar="WHEN", help="只看这时刻之后的窗口")
    parser.add_argument("--until", type=parse_until, default=None, metavar="WHEN", help="只看这时刻之前的窗口")
    parser.add_argument("--json", default=None, help="把完整结果写成 JSON 到这个路径")
    parser.add_argument("--md", default=None, help="把 Markdown 报告写到这个路径")
    parser.add_argument("--csv", default=None, help="把逐节点表写成 CSV 到这个路径")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="工具日志级别（默认 INFO）",
    )
    parser.add_argument("--log-file", default=None, help="工具日志文件；传 none 只走控制台")
    parser.add_argument("--selftest", action="store_true", help="只跑纯逻辑自检")
    return parser


def _write_text(path: str, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = create_argument_parser(prog).parse_args(argv)
    if args.selftest:
        return run_selftest()
    if args.min_samples < 1:
        log.error("--min-samples 必须 >= 1")
        return 2
    if args.since is not None and args.until is not None and args.since > args.until:
        log.error("--since 晚于 --until")
        return 2

    _, log_path = configure_tool_logging(
        "perf_waits", log_file=args.log_file, level=args.log_level
    )
    if log_path:
        log.info("日志 → %s", log_path)

    found, notes = discover(args.logs)
    warnings: list[str] = list(notes)
    for path in found:
        if not path.is_file():
            log.error("找不到日志：%s", path)
            return 2
    if not found:
        log.error("没有找到日志：%s", "、".join(args.logs) or str(DEFAULT_LOG_DIR))
        return 2

    paths, duplicates = dedupe_logs(found)
    if duplicates:
        warnings.append(f"跳过内容重复的日志 {duplicates} 份")
    selected: list[Path] = []
    for path in paths:
        if is_agent_mirror(path):
            warnings.append(f"跳过 agent 镜像日志：{path}")
            continue
        selected.append(path)
    if not selected:
        log.error("没有可统计的日志（只剩下 agent 镜像）")
        return 2
    for target in (args.json, args.md, args.csv):
        if not target:
            continue
        problem = output_error(target, selected)
        if problem:
            log.error(problem)
            return 2
    try:
        selected.sort(key=lambda item: log_span(item)[0])
    except (OSError, ValueError) as exc:
        log.error("读日志时间失败：%s", exc)
        return 1

    node_filter = set(args.node or [])
    phase_filter = set(args.phase or [])
    rev_known = False
    files: list[FileInfo] = []
    all_windows: list[WindowRecord] = []
    all_delays: list[DelayRecord] = []

    for path in selected:
        try:
            scan = scan_file(path, since=args.since, until=args.until)
        except OSError as exc:
            log.error("读日志失败：%s", exc)
            return 1
        attach_targets(scan.windows, scan.dispatches)
        try:
            start = log_span(path)[0]
        except (OSError, ValueError):
            start = scan.first_ts
        rev = ""
        if start is not None:
            rev = log_revision(REPO_ROOT, start)
        rev_known = rev_known or bool(rev)
        files.append(FileInfo(path=path, rev=rev, scan=scan))
        all_windows.extend(scan.windows)
        all_delays.extend(scan.delays)

    present_nodes = {window.node for window in all_windows} | {
        record.node for record in all_delays
    }
    if node_filter:
        missing = sorted(node_filter - present_nodes)
        if missing:
            warnings.append("这些节点没有窗口：" + "、".join(missing))
        all_windows = [window for window in all_windows if window.node in node_filter]
        all_delays = [record for record in all_delays if record.node in node_filter]
    if phase_filter:
        all_windows = [window for window in all_windows if window.phase in phase_filter]
        all_delays = [record for record in all_delays if record.phase in phase_filter]

    all_windows, all_delays, cross_duplicates = dedupe_records(all_windows, all_delays)
    if cross_duplicates:
        warnings.append(
            f"重复的窗口 / 睡眠记录 {cross_duplicates} 条（同毫秒重复或日志重叠），已去掉"
        )

    total_unattributed = sum(info.scan.unattributed_sleeps for info in files)
    total_unattributed_ms = sum(info.scan.unattributed_ms for info in files)
    if total_unattributed:
        warnings.append(
            f"无法归属节点的 sleep {total_unattributed} 条（合计 {total_unattributed_ms} ms）"
            "记为 null，不计入逐节点统计"
        )
    context_events = sum(info.scan.context_events for info in files)
    if context_events:
        warnings.append(f"跳过 phase=context / 空 name 的 WaitFreezes 事件 {context_events} 条")
    stray_samples = sum(info.scan.stray_samples for info in files)
    if stray_samples:
        warnings.append(f"找不到所属窗口的逐帧采样 {stray_samples} 条，已忽略")
    if not rev_known:
        warnings.append("查不到运行版本（不是 git 仓库或日志早于历史），配置对照只按事件参数")

    settings, modules, config_warnings = load_pipeline(Path(args.pipeline_dir))
    warnings.extend(config_warnings)
    if not settings:
        warnings.append(f"当前 pipeline 没读到节点：{args.pipeline_dir}")

    analysis = build_analysis(
        files,
        all_windows,
        all_delays,
        settings,
        args.min_samples,
        warnings,
        len(modules),
    )
    render_text(analysis)

    if args.json:
        payload = build_payload(analysis, [str(path) for path in selected], rev_known)
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json(str(target), payload)
        print(f"JSON：{target}")
    if args.md:
        target = Path(args.md)
        _write_text(str(target), render_markdown(analysis))
        print(f"Markdown：{target}")
    if args.csv:
        target = Path(args.csv)
        _write_text(str(target), render_csv(analysis))
        print(f"CSV：{target}")
    return 0
