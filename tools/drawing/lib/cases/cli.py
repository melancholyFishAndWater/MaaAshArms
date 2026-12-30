"""命令行：参数解析、`main`、遥测注解接线与批量出图循环。

行为与拆分前的单文件版本一致；参数含义见 `tools/drawing/README.md`。
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from tools._logging import configure_tool_logging
from tools.drawing.lib.flow_from_log import (
    DEFAULT_OUTDIR,
    VERSION_SOURCE_CLI,
    VERSION_SOURCE_TELEMETRY,
    FlowOptions,
    MediaEntry,
    parse_log,
    parse_time,
    scan_tasks,
)

from .evidence import (
    _case_matches_card,
    _evidence_case,
    _evidence_event_note,
    _evidence_scene,
    _evidence_on_error_resolver,
    _evidence_task_id,
    _fetch_evidence,
    _has_evidence,
    _in_default_evidence_root,
    _scene_images_missing,
    _terminal_dispatcher,
    _usable_evidence_case,
    set_evidence_dirs,
)
from . import release_mark
from .local_release import LocalReleases, default_root
from .output import (
    MANIFEST_NAME,
    _own_rest,
    artifact_files,
    artifact_issue,
    clear_artifacts,
    load_manifest,
    out_filename,
    prune_artifacts,
    save_manifest,
)
from .overview import OverviewEnvironmentError, run_overview
from .pack import (
    EVIDENCE_ROOT,
    ISSUE_RE,
    Case,
    _evidence_manifest,
    _local_time,
    _pack_version,
    _pick_log,
    _telemetry_module,
    discover_cases,
    issue_name_of,
    load_case,
)
from .runner import run_case
from .release_mark import set_enabled as set_release_mark_enabled
from .scene import (
    MATCH_SECONDS,
    export_scene,
    export_local_scene,
    prune_scene,
    scene_dir,
    scene_entries,
    select_scene,
)
from .signature import code_stages
from .version_filter import VersionFilter, label_of
from ..flowlog.paths import (
    CleanupResult,
    reconcile_outdir,
    should_reconcile_default_outdir,
)

log = logging.getLogger("tools.flow_cases")


def _sentry_failure_hint(exc: Exception) -> str:
    """Sentry CLI 没登录时返回一句可执行的下一步；否则返回空串。

    与 `tools/sentry/lib/report_common.py:authority_error_hint` 同口径（那边给 sentry 子命令
    用）。这里给绘图侧用：刷新遥测库失败后它会退回本地数据，但还会逐 issue 去调 `evidence`
    拉包，每次都白跑一趟联网子进程、每个 issue 再补一条失败告警。
    """
    text = str(exc).lower()
    if "not authenticated" in text or "auth login" in text:
        return (
            "Sentry 没登录：先执行一次 `sentry auth login`（浏览器授权），或把 SENTRY_CONFIG_DIR "
            "指到含已登录 cli.db 的目录。本次跳过证据包拉取，缺包的 issue 直接出概览卡。"
        )
    return ""


def _reconciles_default_outdir(args: argparse.Namespace) -> bool:
    """默认目录按本轮对账、缓存旧绘图：预览 / `--no-prune` 不清。"""
    if args.list_cases or args.telemetry_only:
        return False
    return should_reconcile_default_outdir(args.outdir, keep_old=not args.prune)


def _reconcile_input_paths(args: argparse.Namespace, cases: list[Case]) -> list[str]:
    """本轮输入路径：显式参数 + 实际用到的证据包/图片目录（仅位于 outdir 内者会被保护）。"""
    raw: list[str] = []
    raw.extend(args.case or [])
    for value in (args.vision, args.on_error, args.log_file):
        if isinstance(value, (list, tuple)):
            raw.extend(str(item) for item in value)
        elif value:
            raw.append(value)
    for values in (
        args.local_release,
        args.local_log,
        args.local_debug,
        args.evidence_dir,
    ):
        raw.extend(values or [])
    for case in cases:
        if case.root:
            raw.append(case.root)
        if case.log_path:
            raw.append(case.log_path)
        base = case.root or (os.path.dirname(case.log_path) if case.log_path else "")
        if base:
            for sub in ("vision", "on_error"):
                candidate = os.path.join(base, sub)
                if os.path.isdir(candidate):
                    raw.append(candidate)
    return [str(path) for path in raw if str(path)]


def _failed_issue_files(
    outdir: str,
    manifest: dict,
    failed_issues: set[str],
    labels: dict[str, str],
) -> set[str]:
    """bulk 失败 issue 的旧产物：manifest 记录 + 无记录但名字可认归属的批量命名 png/mmd。

    失败那一次没画出新图，目录里旧图是唯一还能看的；只认归属 `failed_issues` 的记录与
    `<问题号>[...].png` 形状，别的文件不往这里兜。
    """
    if not failed_issues:
        return set()
    keep: set[str] = set()
    raw_cases = manifest.get("cases")
    records: dict = raw_cases if isinstance(raw_cases, dict) else {}
    for name, record in records.items():
        if os.path.basename(name) != name:
            continue
        issue = str(record.get("issue") or "") if isinstance(record, dict) else ""
        if not issue:
            issue = artifact_issue(name)[0]
        if issue and issue in failed_issues:
            keep.add(name)
    try:
        names = sorted(os.listdir(outdir))
    except OSError:
        names = []
    for name in names:
        if name in records or not name.lower().endswith(".png"):
            continue
        issue, rest = artifact_issue(name)
        if issue in failed_issues and _own_rest(rest, labels.get(issue, "")):
            keep.add(name)
    for name in list(keep):
        sidecar = os.path.splitext(name)[0] + ".mmd"
        if os.path.isfile(os.path.join(outdir, sidecar)):
            keep.add(sidecar)
    return keep


def _keep_scene_images(
    manifest: dict,
    *,
    scene_kept: set[str],
    local_scene_kept: set[str],
    failed_issues: set[str],
    target_issues: set[str],
) -> set[str]:
    """本轮要保留的现场图：本轮确认的 + 本次没确认新图的当前/失败 issue 旧图。"""
    keep = set(scene_kept) | set(local_scene_kept)
    raw_images = manifest.get("images")
    records: dict = raw_images if isinstance(raw_images, dict) else {}
    written_issues: set[str] = set()
    for name in scene_kept:
        record = records.get(name)
        if isinstance(record, dict):
            issue = str(record.get("issue") or "")
            if issue:
                written_issues.add(issue)
    for name, record in records.items():
        if os.path.basename(name) != name or not isinstance(record, dict):
            continue
        issue = str(record.get("issue") or "")
        if not issue:
            continue
        if issue in failed_issues or (
            issue in target_issues and issue not in written_issues
        ):
            keep.add(name)
    return keep


def _failed_issue_keys(
    case: Case, manifest: dict, annotation: Any = None
) -> set[str]:
    """一次失败的绘制对应的 issue 键（给 `failed_issues` 用，只收能对上 manifest 的编号）。

    有遥测注解时用 `annotation.chosen` / 卡片 `short_id`；没有注解（列任务阶段失败）或注解
    没确定身份时，退回证据包目录/归档名认出的问题号、issue 形状的 label，以及 manifest 里
    同一来源（`fingerprint.source == case.describe()`）记录上的 `issue`。普通任务名/目录名
    不冒充问题号，认不出返回空集。
    """
    keys: set[str] = set()
    if annotation is not None:
        chosen = str(getattr(annotation, "chosen", "") or "")
        if chosen:
            keys.add(chosen)
        card = getattr(annotation, "card", None)
        card_id = str(getattr(card, "short_id", "") or "") if card is not None else ""
        if card_id:
            keys.add(card_id)
    if keys:
        return keys
    name = issue_name_of(case)
    if name:
        keys.add(name)
    label = str(case.label or "")
    if ISSUE_RE.match(label):
        keys.add(label)
    try:
        source = case.describe()
    except (OSError, ValueError):
        source = ""
    records = manifest.get("cases")
    if source and isinstance(records, dict):
        for record in records.values():
            if not isinstance(record, dict):
                continue
            issue = str(record.get("issue") or "")
            fingerprint = record.get("fingerprint")
            if (
                issue
                and isinstance(fingerprint, dict)
                and fingerprint.get("source") == source
            ):
                keys.add(issue)
    return keys


# `--all-tasks` 整批前的启动数阈值：常规 CI 版本一般只有 2~3 次启动；更多次通常说明不是
# 常规 CI 包（本机 `debug/maafw.log` 实测 12 次启动 / 74 个 `(px, task_id)`），而 task_id 在
# 各进程内从同一个基数重新分配，`--pid` / `--task-id` 单选容易指错运行——整批前先让调用方确认。
BATCH_START_CONFIRM_THRESHOLD = 3


def batch_confirm_required(start_count: int) -> bool:
    """`--all-tasks` 整批前要不要读 stdin 确认：启动数超过阈值就要（CI 常见 2~3 次）。"""
    return start_count > BATCH_START_CONFIRM_THRESHOLD


def start_groups(
    tasks: list[Any],
) -> list[tuple[str, datetime | None, datetime | None, int]]:
    """任务列表按进程（px）归并成 `(px, 最早开始, 最晚结束, 任务数)`，按开始时间排序。

    "启动"就是 `scan_tasks()` 结果里出现过的不同 `px`。时间只用于警告里的范围展示；
    没有时间戳的进程照样算一次启动。
    """
    groups: dict[str, list[Any]] = {}
    for task in tasks:
        groups.setdefault(task.px, []).append(task)
    rows: list[tuple[str, datetime | None, datetime | None, int]] = []
    for px, items in groups.items():
        first = min((t.first_ts for t in items if t.first_ts is not None), default=None)
        last = max((t.last_ts for t in items if t.last_ts is not None), default=None)
        rows.append((px, first, last, len(items)))
    rows.sort(key=lambda row: (row[1] or datetime.min, row[0]))
    return rows


def task_window(task: Any, tasks: list[Any]) -> tuple[datetime | None, datetime | None]:
    """一个任务自己的日志窗口：首条 node done →「同进程下一个任务开始」或末步 + `MATCH_SECONDS`。

    本地任务的失败事件可能晚于最后一个 node done（超时/任务收尾），所以右端不能直接取
    `task.last_ts`；但又不能无边延伸到整份日志——单进程日志里没有后续任务时，`parse_log`
    的判定窗口会落到 `datetime.max`，把别的运行的失败算到它头上（本机 `debug/maafw.log`
    的 11-26 23:01:25 失败就会被多个单步任务误认）。同进程下一个任务的开始是硬边界，
    没有下一个任务时只向外留 `MATCH_SECONDS`（15 分钟），与现场图挑选口径一致。
    """
    same_px = sorted(
        (item for item in tasks if item.px == task.px and item.first_ts is not None),
        key=lambda item: item.first_ts,
    )
    later = [
        item.first_ts
        for item in same_px
        if task.first_ts is not None and item.first_ts > task.first_ts
    ]
    ends: list[datetime] = []
    if later:
        ends.append(min(later))
    if task.last_ts is not None:
        ends.append(task.last_ts + timedelta(seconds=MATCH_SECONDS))
    return task.first_ts, min(ends) if ends else None


def instance_window(task: Any, tasks: list[Any]) -> datetime | None:
    """同一 `(px, task_id)` 的下一实例开始前一刻；没有下一实例时返回 None。

    `--all-tasks` 用这个右界把重启后复用的同号任务分开。不能拿「同进程下一个任务开始」
    当右界：别的 task_id 可能只是本任务同步 `run_task` 的子链，外层回来后的步骤仍属于本实例。
    """
    same = sorted(
        (
            item
            for item in tasks
            if item.px == task.px
            and item.task_id == task.task_id
            and item.first_ts is not None
        ),
        key=lambda item: (item.first_ts, item.instance),
    )
    for index, item in enumerate(same):
        if item is task or (task.instance and item.instance == task.instance):
            nxt = same[index + 1] if index + 1 < len(same) else None
            if nxt is not None and nxt.first_ts is not None:
                return nxt.first_ts - timedelta(microseconds=1)
            return None
    return None


def _fmt_dt(ts: datetime | None) -> str:
    return ts.strftime("%Y-%m-%d %H:%M:%S") if ts else "?"


def _confirm_batch_starts(
    groups_by_case: list[
        tuple[str, list[tuple[str, datetime | None, datetime | None, int]]]
    ],
) -> bool:
    """多次启动警告 + 读一行 stdin：只有 `y`（去空白、忽略大小写）才继续。"""
    total_starts = sum(len(rows) for _label, rows in groups_by_case)
    total_tasks = sum(sum(row[3] for row in rows) for _label, rows in groups_by_case)
    log.warning(
        "警告：--all-tasks 要整批绘制 %d 次启动、%d 个任务；常规 CI 版本一般只有 2~3 次启动"
        "（本工具阈值 %d），更多次通常不是常规 CI 包。task_id 在每个进程内从同一个基数"
        "重新分配，--pid / --task-id 单选容易指错运行。",
        total_starts,
        total_tasks,
        BATCH_START_CONFIRM_THRESHOLD,
    )
    for label, rows in groups_by_case:
        shown = rows[:5]
        ranges = "；".join(
            f"{px} {_fmt_dt(first)} ~ {_fmt_dt(last)}（{count} 个任务）"
            for px, first, last, count in shown
        )
        more = f"；…另 {len(rows) - len(shown)} 次" if len(rows) > len(shown) else ""
        log.warning(
            "  日志/证据包 %s：%d 次启动、%d 个任务：%s%s",
            label,
            len(rows),
            sum(row[3] for row in rows),
            ranges,
            more,
        )
    print(
        "继续整批绘制？输入 y 确认，其它任意输入取消：",
        file=sys.stderr,
        end="",
        flush=True,
    )
    answer = sys.stdin.readline()
    return answer.strip().lower() == "y"


def _mismatch_refetch_allowed(
    card: Any,
    case: Case,
    *,
    fetch_evidence: bool,
    telemetry_offline: bool,
    sentry_down: bool,
    fetched: set[str],
) -> tuple[bool, str]:
    """标题/事件错配的旧包能不能按最新事件重拉；返回 `(允许, 不允许的原因)`。

    只在默认 `temp/evidence` 根下重拉：`evidence` 只往那里写，`--evidence-dir` 给的包重拉
    也改不到它。离线、`--no-fetch-evidence`、Sentry 不可用或这一轮已经拉过一次时不重拉。
    """
    short_id = str(getattr(card, "short_id", "") or "")
    if short_id in fetched:
        return False, "这一轮已经拉过一次证据包，不重复拉"
    if not fetch_evidence:
        return False, "没开 --fetch-evidence，不重拉"
    if telemetry_offline:
        return False, "离线模式不重拉"
    if sentry_down:
        return False, "Sentry 不可用，不重拉"
    if not _in_default_evidence_root(case):
        return False, f"包不在 {EVIDENCE_ROOT} 下（--evidence-dir 给的），重拉改不到它"
    return True, ""


def _with_telemetry(options: FlowOptions, annotation) -> FlowOptions:
    """把遥测结论并进 options：产物名用问题号、注记带上、release 当版本基线。"""
    version = options.version or annotation.version or None
    source = options.version_source or (
        VERSION_SOURCE_TELEMETRY if annotation.version else ""
    )
    return replace(
        options,
        extra_notes=list(annotation.notes) or options.extra_notes,
        issue=annotation.chosen or options.issue,
        version=version,
        version_source=source,
    )


def _failure_event(
    case: Case | None,
    options: FlowOptions | None,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> Any | None:
    """这份**画出来的日志**里最晚的一条失败事件。

    现场图必须按"这次画的那次运行"挑，不能按证据包的最新事件挑：实测 `PYTHON-3J` 用
    `--telemetry-issue` 画的是 01:14 那次历史运行，而证据包是 13:51 那次——按包挑会把
    12 小时后的图当成本次的现场。失败事件是 `kind="event" and not completed`
    （`Task timeout` / `invalid node id` / `node not completed` / `动作失败` / `失败 X`）；
    `任务开始`（`kind="task"`）与任务收尾不算。解析走 `parse_log` 的进程内缓存。
    """
    if case is None or options is None:
        return None
    # 显式 `--from/--to` 优先，与本地任务自己的窗口取交集；两边都不给才读整份日志。
    t_from = options.t_from
    t_to = options.t_to
    if window_start is not None:
        t_from = max(t_from, window_start) if t_from else window_start
    if window_end is not None:
        t_to = min(t_to, window_end) if t_to else window_end
    try:
        parsed = parse_log(
            case.log_source(),
            t_from,
            t_to,
            options.task_id,
            options.keep_internal,
            px=options.px,
        )
    except (OSError, TypeError, ValueError):
        return None
    fails = [
        event
        for event in parsed.events
        if event.kind == "event" and not event.completed
    ]
    return max(fails, key=lambda event: event.ts) if fails else None


def _failure_time(case: Case | None, options: FlowOptions | None) -> datetime | None:
    """失败时刻：`_failure_event` 的 `ts`；日志里没有失败事件时返回 None。"""
    event = _failure_event(case, options)
    return event.ts if event is not None else None


def _failure_node(event: Any | None) -> str:
    """失败事件对应的节点名；`Step` 没有单独存 node，按事件类型从 `action` / `name` 取。

    取不到时返回空串（`select_scene` 仍按失败时刻挑图，只是不优先同名节点）。
    """
    if event is None:
        return ""
    name = str(getattr(event, "name", "") or "")
    for prefix in ("识别超时 ", "疑似识别超时 ", "节点失败（原因未知） "):
        if name.startswith(prefix):
            return name[len(prefix):]
    if (
        name in ("invalid node id", "node not completed")
        or name.startswith("动作失败 ")
        or name == "动作未派发"
    ):
        return str(getattr(event, "action", "") or "")
    return ""


def _scene_anchor(
    card: Any, pack_case: Case | None, options: FlowOptions | None = None
) -> tuple[datetime | None, bool]:
    """这次失败的**时刻**，以及它是不是从日志里认出来的真实失败时刻。

    顺序：① 画出来的那份日志里的失败事件（最可靠，和图上贴的图同一次运行）；
    ② 证据包 `event.received`；③ 卡片的 `received`。
    ②③ 不是真失败时刻（实测 `PYTHON-3B`：卡片 `13:52Z`、包里失败事件 `09:33Z`），所以只有
    ① 才允许后面用 `MATCH_SECONDS` 卡"离得太远的图不算"。
    """
    found = _failure_time(pack_case, options)
    if found is not None:
        return found, True
    candidates: list[Case | None] = [pack_case] if pack_case is not None else []
    candidates.append(_evidence_case(card.short_id))
    for case in candidates:
        if case is None:
            continue
        event = _evidence_manifest(case).get("event") or {}
        received = _local_time(str(event.get("received") or ""))
        if received is not None:
            return received, False
    return _local_time(str(getattr(card, "received", "") or "")), False


def _scene_for(
    card: Any,
    pack_case: Case | None,
    options: FlowOptions | None,
    outdir: str,
    manifest: dict,
    origin: str,
) -> list[str]:
    """导出一个 issue 的现场图：遥测证据包优先，遥测没图时用补充日志包里对得上的那张。

    返回写进 `images/` 的文件名（含内容没变、只是确认过的那些）。两个来源都没图时返回空表：
    清理时这一条会保住上一轮的图，不因为这次拿不到图就删掉。
    """
    when, exact = _scene_anchor(card, pack_case, options)
    limit = MATCH_SECONDS if exact else None
    node = str(getattr(card, "node_name", "") or "")
    entries: list[tuple[MediaEntry, bool]] = [
        (MediaEntry(member=path, path=path), False)
        for path in _evidence_scene(card.short_id, when, node, max_gap=limit, card=card)
    ]
    local_matched = bool(
        options and any(kind == "local" for _text, kind in options.extra_notes)
    )
    if (
        not entries
        and pack_case is not None
        and (origin == "case" or (local_matched and exact))
        and _case_matches_card(pack_case, card) is not False
    ):
        # 补充日志包（`--case` 的 debug 目录 / 导出包）：按失败时刻认"命中图"，
        # 名字带 `_日志包`，与遥测自带的那张分开
        entries = [
            (entry, True)
            for entry in select_scene(
                scene_entries(pack_case.on_error()), when, node, max_gap=limit
            )
        ]
    return export_scene(
        outdir,
        manifest,
        issue=card.short_id,
        label=str(getattr(card, "label", "") or ""),
        entries=entries,
        origin=origin,
    )


def _assist_pack(
    case: Case,
    options: FlowOptions,
    task_id: int | None,
    local: LocalReleases | None,
    label: str = "",
    event_id: str = "",
    entry: str = "",
) -> tuple[Case, FlowOptions] | None:
    """本地 release 里认得出同一次运行：换成本地完整日志 + 本地图片，并加一条注记。

    只用**内容对账**（`local_release.find`：日志行逐字相同 + 同 task + 同任务入口）。对不上就
    返回 None——不按时间挑运行：本地日志的文件名是轮转时刻、不是内容区间，同一小时里可能有好几份。
    `entry`（如 `TaskFeidu`）用来区分同一 task_id 在不同任务间复用的情况（PYTHON-57）。
    认出来之后，`Case` 只带那份日志（`root` 留空）：`vision()` / `on_error()` 按"日志所在
    目录"解析，正好是本地 `<debug>/vision`、`<debug>/on_error`。
    """
    if local is None:
        return None
    run = local.find(
        case, task_id, label=label or case.label, event_id=event_id, entry=entry
    )
    if run is None:
        return None
    version = options.version or _pack_version(case)
    local_case = Case(label=case.label, log_path=run.log_path)
    from tools.drawing.lib.flowlog.logparse import parse_log

    def completeness(candidate: Case) -> tuple[int, int, int]:
        try:
            parsed = parse_log(
                candidate.log_source(),
                options.t_from,
                options.t_to,
                task_id,
                False,
                px=options.px,
            )
        except (OSError, ValueError, TypeError):
            return (-1, -1, -1)
        # node-done 是真实执行记录；其次比较步骤/事件覆盖，截断记录越少越好。
        return (
            (
                sum(step.kind == "hit" for step in parsed.steps)
                if not parsed.derived_from
                else 0
            ),
            len(parsed.steps) + len(parsed.events),
            -parsed.stats.truncated_skipped,
        )

    if completeness(local_case) <= completeness(case):
        log.info("本地日志未比证据包更完整，保留原来源：%s", label or case.label)
        return None
    notes = list(options.extra_notes)
    event_note = _evidence_event_note(case)
    if event_note is not None:
        log.info("提示：%s", event_note[0])
    notes.extend((line, "local") for line in run.note_lines())
    return (
        Case(label=case.label, log_path=run.log_path),
        replace(
            options,
            version=version,
            version_source=options.version_source
            or (VERSION_SOURCE_TELEMETRY if version else ""),
            extra_notes=notes,
        ),
    )


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description="把一个证据包（debug 目录 / MFA 导出 zip / 多卷）渲染成流程图，产出落到 temp/flow/",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--case",
        nargs="+",
        required=False,
        help="证据包：一个 debug 目录、一个/多个归档（多卷一起给）、或一份日志文件；"
        "配合 --telemetry-bulk 时是可选的（不带就只画遥测概览卡）",
    )
    ap.add_argument(
        "--vision",
        nargs="+",
        action="extend",
        default=None,
        help="截图目录或归档（可给多个 zip / 多卷 -partNN.zip；默认取 `<case>/vision`；"
        "传单个日志文件时取日志所在目录的 `vision/`）",
    )
    ap.add_argument(
        "--on-error",
        dest="on_error",
        nargs="+",
        action="extend",
        default=None,
        help="on_error 现场图目录或归档（可给多个 zip / 多卷；默认取 `<case>/on_error`，"
        "单日志文件同理取日志所在目录）",
    )
    ap.add_argument(
        "--outdir",
        default=DEFAULT_OUTDIR,
        help=f"输出目录（默认 {DEFAULT_OUTDIR}；使用默认目录时画完后按本轮对账清理无关文件，"
        "保留本轮产物、输入与对应现场图；指向别处不清空）",
    )
    ap.add_argument("--from", dest="t_from", default=None, help="起始时间")
    ap.add_argument("--to", dest="t_to", default=None, help="结束时间")
    ap.add_argument("--task-id", type=int, default=None, help="只看某个 task_id")
    ap.add_argument(
        "--pid",
        default=None,
        help="只看某个进程（Px<进程号>）。一份 maafw.log 里常有两个进程复用同一 task_id，"
        "只给 --task-id 会把两趟混进同一张图，步骤数对不上就是它",
    )
    ap.add_argument("--cut-on", default=None, help="手动指定分轮节点（逗号分隔）")
    ap.add_argument(
        "--max-rounds", type=int, default=40, help="最多画多少轮（默认 40）"
    )
    ap.add_argument(
        "--collapse", type=int, default=3, help="连续同名节点折叠阈值（默认 3）"
    )
    ap.add_argument("--no-thumbs", dest="thumbs", action="store_false", help="不贴截图")
    ap.add_argument(
        "--no-parents",
        dest="parents",
        action="store_false",
        help="框里不写父节点那一行（父节点 = 本轮的派发者，来自 Node.NextList 事件）",
    )
    ap.add_argument(
        "--no-overlay",
        dest="overlay",
        action="store_false",
        help="不合并重复轮次（默认把连续、同形、整轮无截图且无失败框的轮次并成一列）",
    )
    ap.add_argument(
        "--overlay-min",
        type=int,
        default=2,
        help="连续几轮同形才合并（默认 2；0 或 1 等于关闭）",
    )
    ap.add_argument("--mermaid", action="store_true", help="额外输出 .mmd")
    ap.add_argument(
        "--version",
        default=None,
        help="手动指定资源版本（vX.Y.Z）作为「疑似过时」的基线；不传时遥测证据包会自己从 "
        "evidence.json 的 release 取，本地日志从「资源版本：vX.Y.Z」、同装 MFA 日志或安装根 "
        "interface.json 取",
    )
    ap.add_argument(
        "--telemetry",
        dest="telemetry",
        action="store_true",
        help="关联遥测问题（默认开）：按日志里的失败节点在本地遥测库反查，把问题号/次数/release "
        "写进注记与产物名，并用那个 release 当「疑似过时」基线",
    )
    ap.add_argument(
        "--no-telemetry",
        dest="telemetry",
        action="store_false",
        help="不关联遥测（纯离线）",
    )
    ap.add_argument(
        "--telemetry-offline",
        action="store_true",
        help="只读本地遥测库、不联网刷新（库不存在时就不反查）",
    )
    ap.add_argument(
        "--telemetry-issue",
        default=None,
        help="指定问题号（如 PYTHON-2X），不再自动反查",
    )
    ap.add_argument(
        "--telemetry-version",
        dest="telemetry_version",
        action="append",
        metavar="SPEC",
        help="只画版本满足条件的遥测 issue：`>=v1.0.0-beta.61` / `<=v1.0.0-beta.55` / "
        "`==v1.0.0-beta.60`（运算符可省，默认 ==）；可重复，多条按「且」叠加（给上下界就是范围）。"
        "排序口径 alpha < beta < rc < 正式版，所以 `>=v1.0.0-beta.61` 也命中 rc 与 v1.0.0。"
        "release 解析不出本项目版本的 issue 不算命中；命中的 issue 版本不在范围的包（--case）跳过",
    )
    ap.add_argument(
        "--telemetry-days",
        type=int,
        default=14,
        help="本地遥测库保留最近 N 天（默认 14）",
    )
    ap.add_argument(
        "--telemetry-gap", type=int, default=3, help="反查的时间窗（天，默认 3）"
    )
    ap.add_argument(
        "--telemetry-max-age",
        dest="telemetry_max_age",
        type=float,
        default=300.0,
        metavar="SECONDS",
        help="本地遥测库多少秒内刷新过就直接复用、不再起 sentry 子进程（默认 300；"
        "0 = 每次刷新）",
    )
    ap.add_argument(
        "--telemetry-timeout",
        dest="telemetry_timeout",
        type=float,
        default=30.0,
        metavar="SECONDS",
        help="单次 Sentry 调用超时秒数（默认 30，最多尝试 3 次）",
    )
    ap.add_argument(
        "--telemetry-refresh",
        dest="telemetry_refresh",
        action="store_true",
        help="忽略 --telemetry-max-age，强制联网刷新本地遥测库",
    )
    ap.add_argument(
        "--telemetry-keep-resolved",
        action="store_true",
        help="本地遥测库保留已解决/已忽略的 issue（默认清掉）",
    )
    ap.add_argument(
        "--telemetry-only", action="store_true", help="只打印反查到的遥测问题，不画图"
    )
    ap.add_argument("--force", action="store_true", help="忽略 manifest，强制重画")
    ap.add_argument(
        "--no-release-mark",
        dest="release_mark",
        action="store_false",
        help="不给产物名加「_已修复待发版」：默认会看 git——issue 的修复提交已经在最新 tag "
        "之后（还没打 tag 发版）时，图名追加这段，表示「已修、等发版」；只看 git、不联网，"
        "读不出 git 历史就不加。标记只改名不重画（图的内容没变）",
    )
    ap.add_argument(
        "--clean-flow",
        dest="clean_flow",
        action="store_true",
        help="批量出图（--telemetry-bulk）前先显式清空输出目录里的 png/mmd、images/ 与 manifest，"
        "再整批重画（默认目录平时画完后按本轮对账清理，这里用于想先整清再画；自定义 --outdir 也用它）。"
        "非默认目录默认是增量：manifest 里分步摘要一致就跳过，只在画完后删掉不属于本次 issue 集合、"
        "或已被本次重画取代的旧产物；同一目录下 explore-csv 落的 .log 与子目录不动",
    )
    ap.add_argument(
        "--no-prune",
        dest="prune",
        action="store_false",
        help="增量出图但保留旧产物（同时跳过默认目录的对账清理）；"
        "与版本/issue/task/进程/时间窗过滤及 --clean-flow 互斥",
    )
    ap.add_argument(
        "--evidence-dir",
        dest="evidence_dir",
        action="append",
        metavar="DIR",
        help="批量遥测模式下找证据包的根目录（可重复，先给的先找）：认 `<DIR>/<问题号>/debug`、"
        "`<DIR>/<问题号>/` 直接放日志、根目录名就是问题号三种布局，也认 `<DIR>` 下文件名带"
        f"问题号的归档（多卷一起给）。默认 {EVIDENCE_ROOT}（`evidence` 命令的产出位置，总会兜底）",
    )
    ap.add_argument(
        "--telemetry-bulk",
        action="store_true",
        help="批量出图：遍历本地遥测库里所有未解决 issue，每个出一张图；"
        "给了 --case 就用它给命中的 issue 出完整流程（作为补充），"
        "没命中的用该 issue 自己的证据包出完整流程（搜索根见 --evidence-dir）；"
        "连证据包都没有才出概览卡。默认目录也按 manifest 增量，画完后按本轮对账清理无关文件；"
        "自定义 --outdir 按分步摘要增量跳过，见 docs/packs.md 的「增量绘制与旧产物清理」",
    )
    ap.add_argument(
        "--fetch-evidence",
        dest="fetch_evidence",
        action="store_true",
        default=True,
        help="本地没有证据包时自动调 `evidence` 拉取（默认开，需联网）；拉到了就用真实日志出流程",
    )
    ap.add_argument(
        "--no-fetch-evidence",
        dest="fetch_evidence",
        action="store_false",
        help="不自动拉取缺失的证据包（离线或不想联网时用）",
    )
    ap.add_argument(
        "--local-release",
        dest="local_release",
        action="append",
        default=None,
        metavar="DIR",
        help="本地 release 安装目录（可重复；默认根 D:/MaaAshArms 或环境变量 "
        "MAA_DRAWING_LOCAL_ROOT 永远兜底，给的是**叠加**不是替换）："
        "画证据包时按**内容**对账（证据包日志里的行在本地日志里逐字相同 + 同 task），认得出"
        "同一次运行就用它在本地的完整日志、vision/ 与 on_error/ 辅助绘图；认不出就不用"
        "（不按时间猜——本地日志名是轮转时刻，不是内容区间）",
    )
    ap.add_argument(
        "--local-log",
        nargs="+",
        action="extend",
        default=None,
        metavar="PATH",
        help="辅助面板 log/logs 目录或单份日志；可传多个、可重复，不要求安装根",
    )
    ap.add_argument(
        "--local-debug",
        nargs="+",
        action="extend",
        default=None,
        metavar="PATH",
        help="辅助 debug 目录或单份框架日志；可传多个、可重复，包含全部轮转日志",
    )
    ap.add_argument(
        "--no-local-release",
        dest="no_local_release",
        action="store_true",
        help="不让本地 release 参与绘图：只用证据包自己的日志与图片",
    )
    ap.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别（默认 INFO）；DEBUG 会多打解析/匹配细节",
    )
    ap.add_argument(
        "--log-file",
        default=None,
        help="日志文件路径（默认按运行时间戳建 temp/logs/flow_cases_<时间戳>_<pid>.log）；"
        "传 none / 空 只走控制台不写文件",
    )
    ap.add_argument(
        "--list-cases", action="store_true", help="只列出发现的证据包，不画"
    )
    ap.add_argument(
        "--all-tasks",
        action="store_true",
        help="按任务逐个输出（一个 (进程, task_id) 一张图）。任务号在各进程内复用，"
        "不加这个参数时整份日志混画一张；加了之后文件名带 _task<id>_px<进程>",
    )
    ap.set_defaults(thumbs=True, telemetry=True, prune=True, release_mark=True)
    return ap


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # reconfigure() 定义在 io.TextIOWrapper 上，而 sys.stdout 的静态类型是 typing.TextIO
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")

    parser = create_argument_parser(prog)
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments)
    from tools._cli_args import check_explicit_args

    check_explicit_args(
        parser,
        arguments,
        conflicts=(
            ("--telemetry", "--no-telemetry"),
            ("--fetch-evidence", "--no-fetch-evidence"),
            ("--telemetry-bulk", "--no-telemetry"),
            ("--telemetry-refresh", "--telemetry-offline"),
            ("--local-release", "--no-local-release"),
            ("--local-log", "--no-local-release"),
            ("--local-debug", "--no-local-release"),
            ("--list-cases", "--telemetry-only"),
            ("--all-tasks", "--task-id"),
            ("--no-overlay", "--overlay-min"),
            *(
                ("--no-telemetry", flag)
                for flag in (
                    "--telemetry-only",
                    "--telemetry-version",
                    "--telemetry-issue",
                    "--telemetry-refresh",
                )
            ),
        ),
        requires=(("--clean-flow", "--telemetry-bulk"),),
    )
    if args.telemetry_only and not args.case:
        parser.error("--telemetry-only 需要 --case <日志/证据包> 才能反查")
    filters = [
        flag
        for flag, value in (
            ("--telemetry-version", args.telemetry_version),
            ("--telemetry-issue", args.telemetry_issue),
            ("--task-id", args.task_id),
            ("--pid", args.pid),
            ("--from", args.t_from),
            ("--to", args.t_to),
        )
        if value is not None
    ]
    if not args.prune and filters:
        parser.error("--no-prune 与范围过滤参数互斥：" + "、".join(filters))
    if args.clean_flow and not args.prune:
        parser.error("--clean-flow 与 --no-prune 互斥：不能同时清空并保留旧产物")
    if args.clean_flow and (args.telemetry_only or args.list_cases):
        parser.error("--clean-flow 与只读预览 --telemetry-only / --list-cases 互斥")
    set_evidence_dirs(args.evidence_dir)
    _, log_path = configure_tool_logging(
        "flow_cases", log_file=args.log_file, level=args.log_level
    )
    if log_path:
        log.info("日志 → %s", log_path)
    if args.telemetry_only and not args.telemetry:
        log.error("--telemetry-only 要开着遥测（别同时给 --no-telemetry）。")
        return 1
    if not args.case and not args.telemetry_bulk:
        log.error("需要 --case <证据包> 或 --telemetry-bulk（两者都不给画不了）。")
        return 1
    if args.telemetry_only and not args.case:
        log.error("--telemetry-only 需要 --case <日志/证据包> 才能反查。")
        return 1
    if args.telemetry_bulk:
        # 批量出图以遥测库为驱动，遥测必须开（默认就开，这里只是兜底 --no-telemetry）
        args.telemetry = True
    # 版本筛选（--telemetry-version）：先解析成条件，后面统一用 `version_filter` 判定。
    # 放在 bulk 开遥测之后，这样 `--telemetry-bulk --no-telemetry --telemetry-version …` 不算冲突。
    version_filter: VersionFilter | None = None
    if args.telemetry_version:
        if not args.telemetry:
            log.error("--telemetry-version 要开着遥测（别同时给 --no-telemetry）。")
            return 1
        try:
            version_filter = VersionFilter.parse(args.telemetry_version)
        except ValueError as exc:
            log.error("错误：%s", exc)
            return 1
    try:
        t_from, t_to = parse_time(args.t_from), parse_time(args.t_to)
    except SystemExit as exc:
        log.error("错误：%s", exc)
        return 1

    options = FlowOptions(
        t_from=t_from,
        t_to=t_to,
        task_id=args.task_id,
        px=args.pid,
        cut_on=args.cut_on,
        max_rounds=args.max_rounds,
        collapse=args.collapse,
        thumbs=args.thumbs,
        parents=args.parents,
        overlay=args.overlay,
        overlay_min=args.overlay_min,
        version=args.version,
        version_source=VERSION_SOURCE_CLI if args.version else "",
    )

    # 证据包加载与任务扫描提前到遥测初始化之前：`--all-tasks` 的多次启动确认必须在任何副作用
    # 之前（不联网刷新遥测库、不创建/清空 --outdir、不写 manifest、不导图）；工具日志文件按约定
    # 已经先建好，不算产物副作用。`--telemetry-bulk` 且没有 `--case` 时以遥测库为驱动，跳过这段。
    cases: list[Case] = []
    tasks_by_case: dict[int, list[Any]] = {}
    scan_errors: dict[int, Exception] = {}
    if args.case:
        single = args.case[0] if len(args.case) == 1 else None
        whole_dir = (
            single is not None
            and os.path.isdir(single)
            and not _pick_log(single)
        )
        try:
            cases = (
                discover_cases(single)
                if whole_dir and single is not None
                else [load_case(args.case, task_id=options.task_id)]
            )
        except (FileNotFoundError, ValueError) as exc:
            log.error("错误：%s", exc)
            return 1
        if not cases:
            log.error("错误：%s 下没找到带日志的证据包。", single)
            return 1
        if args.all_tasks or args.telemetry_bulk:
            for case in cases:
                try:
                    tasks = scan_tasks(
                        case.log_source(), options.t_from, options.t_to
                    )
                    if options.px:
                        tasks = [task for task in tasks if task.px == options.px]
                    if options.task_id is not None:
                        tasks = [task for task in tasks if task.task_id == options.task_id]
                    tasks_by_case[id(case)] = tasks
                except (OSError, TypeError) as exc:
                    scan_errors[id(case)] = exc

    # `--telemetry-only` 是只读预览（只打印匹配结果后 return 0），不走整批确认。
    if (
        args.all_tasks
        and not args.telemetry_bulk
        and not args.telemetry_only
        and not args.list_cases
    ):
        groups_by_case = [
            (case.label, start_groups(tasks_by_case[id(case)]))
            for case in cases
            if id(case) in tasks_by_case
        ]
        start_count = sum(len(rows) for _label, rows in groups_by_case)
        task_count = sum(
            sum(row[3] for row in rows) for _label, rows in groups_by_case
        )
        if batch_confirm_required(start_count):
            if not _confirm_batch_starts(groups_by_case):
                # 取消必须发生在任何产物副作用之前；这里也还没创建 --outdir。
                print("已取消：输入的不是 y（本次未画图、未创建输出目录）。", file=sys.stderr)
                return 2
        elif start_count:
            log.info(
                "整批：%d 次启动、%d 个任务 → %d 张图",
                start_count,
                task_count,
                task_count,
            )

    # `--list-cases` 只是列本地证据包：默认不初始化/刷新遥测、不发现本地 release，
    # 不能因为 Sentry 未登录与列表无关而失败。显式 `--telemetry-offline` 时仍按
    # “读本地库、不联网”的契约走到下面的 load_index（不 refresh）。
    if args.list_cases and not (args.telemetry and args.telemetry_offline):
        for case in cases:
            print(f"{case.label}\t{case.describe()}")
        return 0

    # 遥测（默认开）：先刷新一次本地库，之后每个包都只在本地查。
    # 刷新失败直接停止；只有显式 offline 才读取旧库。
    telemetry = _telemetry_module()
    telemetry_data: dict | None = None
    # Sentry CLI 不可用（没登录 / 凭据打不开）：刷新失败后不再逐 issue 重试拉包
    sentry_down = False
    if args.telemetry:
        if args.telemetry_offline:
            telemetry_data = telemetry.load_index()
        else:
            try:
                telemetry_data, changes = telemetry.load_or_refresh(
                    max_age=args.telemetry_max_age,
                    force=args.telemetry_refresh,
                    days=args.telemetry_days,
                    keep_resolved=args.telemetry_keep_resolved,
                    timeout=args.telemetry_timeout,
                )
                for change in changes:
                    log.info("提示：%s", change)
            except (RuntimeError, OSError, ImportError) as exc:
                log.error("遥测刷新失败，已停止绘图（未使用旧库回退）：%s", exc)
                hint = _sentry_failure_hint(exc)
                if hint:
                    log.error("%s", hint)
                return 1
    cards = telemetry.load_cards(telemetry_data) if telemetry_data else []
    # 问题名（遥测卡上的 `Reward` / `Factory`…）：进产物名，清理时也用它认
    # `PYTHON-3B_Reward.png` 这类带问题名的名字（版本筛掉的也要留着 label，否则清不掉）
    labels_by_issue = {
        card.short_id: card.label for card in cards if getattr(card, "label", "")
    }
    if version_filter is not None:
        # 筛一次库，后面（批量出图 / --telemetry-only）都用筛过的这批。
        # 两处排除分开说：`release` 缺失是数据不全，不是被条件筛掉的。
        total = len(cards)
        cards, no_version, out_of_range = version_filter.partition(cards)
        log.info(
            "版本筛选 %s：库内 %d 个 issue → 命中 %d 个"
            "（%d 个没有可解析 release、%d 个版本不在范围内）",
            version_filter.describe(),
            total,
            len(cards),
            len(no_version),
            len(out_of_range),
        )
        if cards:
            # 命中的名字要列出来：同一命令两次跑的张数会随库刷新变化（有人 resolve / 来了新问题），
            # 只报个数看不出是"库被清了"还是"新问题进来了"
            log.info("命中的 issue：%s", "、".join(card.short_id for card in cards))

    # 本地 release 辅助（默认开）：只按内容对账，认不出就不用；根不存在就当没给。
    # `--local-release` 可重复，默认根永远兜底（给的是叠加，不是替换——一个根只装得下一台
    # 机器的 debug/，换掉默认根会让默认根里的日志整体失效）。
    local: LocalReleases | None = None
    if args.no_local_release:
        log.info("本地 release 辅助：--no-local-release，只用证据包自己的文件")
    else:
        roots: list[str] = [*(args.local_release or []), default_root()]
        try:
            local = LocalReleases.discover(
                roots,
                log_paths=args.local_log,
                debug_paths=args.local_debug,
            )
        except ValueError as exc:
            parser.error(str(exc))
        if local is None:
            log.info(
                "提示：本地 release 不可用（%s 的 debug/ 下都没有日志），本次只用证据包自己的文件",
                "、".join(roots),
            )
        else:
            log.info(
                "本地 release 辅助：%s（%d 份日志，按内容对账；--local-release 可重复，默认根兜底）",
                local.describe(),
                len(local.logs()),
            )

    if args.list_cases:
        for case in cases:
            print(f"{case.label}\t{case.describe()}")
        return 0

    # `--clean-flow` 仍是显式整清（批量出图前清 png/mmd、images/ 与 manifest）；默认目录
    # 不再绘制前自动清空——画完后由下方 `_reconciles_default_outdir` 按本轮对账清理。
    if args.telemetry_bulk and args.clean_flow:
        args.force = True
        removed = clear_artifacts(args.outdir)
        if removed:
            log.info(
                "批量出图前清空输出目录（--clean-flow）：%s（删掉 %d 个旧产物）",
                args.outdir,
                removed,
            )
        else:
            log.info(
                "批量出图前清空输出目录（--clean-flow）：%s（没有旧产物）", args.outdir
            )
    # `--telemetry-only` 是只读预览：不创建输出目录、不读也不写 manifest。
    if not args.telemetry_only:
        os.makedirs(args.outdir, exist_ok=True)
    manifest = (
        {"schema": 2, "cases": {}}
        if args.telemetry_only
        else load_manifest(args.outdir)
    )
    set_release_mark_enabled(args.release_mark)
    label, marked = release_mark.fixed_issue_ids()
    if marked:
        # 只影响产物名（标记出现/消失时只改名、不重画），所以单独打一行，不与"代码摘要"混在一起
        log.info(
            "已修复待发版（%s）：%s；这些图的名字会带「_%s」，打新 tag 推送后自动去掉",
            label,
            "、".join(sorted(marked)),
            release_mark.RELEASE_MARK,
        )
    elif args.release_mark:
        log.info(
            "已修复待发版：最新 tag 之后没有 Fixes 的提交（%s）", label or "无可用范围"
        )
    else:
        log.info("已修复待发版：--no-release-mark，产物名不加标记")
    code_now = code_stages()
    if args.telemetry_bulk:
        # 把"这次哪类代码变了"先摆出来：读取实现变了只会让下一轮多读一遍日志，
        # 绘制实现变了才会整批重画（判据见 `flowlog/trace.py`）
        previous = manifest.get("signature")
        previous = previous if isinstance(previous, dict) else {}
        log.info(
            "代码摘要：读取实现 %s，绘制实现 %s%s",
            code_now["parse_impl"],
            code_now["raster_impl"],
            (
                "（上次 读取 %s / 绘制 %s：%s）"
                % (
                    previous.get("parse_impl", "?"),
                    previous.get("raster_impl", "?"),
                    "没变" if dict(previous) == code_now else "变了，受影响的图会重画",
                )
                if previous
                else "（没有上次记录）"
            ),
        )
    drawn = skipped = failed = 0

    # 每个证据包要画的任务。默认一个（`--task-id` 指定，或全部混画一张）；
    # `--all-tasks` / `--telemetry-bulk` 时按 `(进程, task_id)` 逐个输出——task_id 在各进程内复用，
    # 只按编号切会把两次不同运行的任务混进同一张图。批量出图必须按任务切：
    # 命中的 issue 才能各出一张完整流程、文件名用问题号。
    drawn_issues: set[str] = set()
    # 现场图来源：问题号 → (遥测卡, 补充日志包)。遥测包没图的 issue 才用得到第二个，
    # 没有日志包命中时是 None（那就只导遥测的那张 / 一张都不导）。
    scene_sources: dict[str, tuple[Any, Case | None, FlowOptions]] = {}
    scene_invalidated: set[str] = set()
    # 本次保留的产物名（画成功 + 按轨迹跳过的）：默认目录对账时只有"不在这个集合里"的旧产物
    # 会被删；自定义目录的批量清理也用它。
    kept: set[str] = set()
    # 本次什么都没画出来的 issue：清理时保住它们的旧图（重画失败时那张是唯一能看的）
    failed_issues: set[str] = set()
    # 本轮已经拉过证据包的 issue：缺日志、缺现场图各可能触发一次拉取，同一轮不重复拉
    fetched: set[str] = set()
    # 没有遥测身份的任务的失败现场图来源：画成之后的 `Case` / `FlowOptions` / 任务入口名 /
    # 任务窗口 / 这次实际贴上的现场图（manifest 跳过时为 None）。统一在整轮画完后导图。
    local_scene_sources: list[
        tuple[
            Case,
            FlowOptions,
            str,
            tuple[datetime | None, datetime | None],
            list[MediaEntry] | None,
        ]
    ] = []
    jobs: list[
        tuple[Case, FlowOptions, str, tuple[datetime | None, datetime | None]]
    ] = []
    for case in cases:
        if args.all_tasks or args.telemetry_bulk:
            if id(case) in scan_errors:
                failed += 1
                failed_issues.update(_failed_issue_keys(case, manifest))
                log.error("错误：%s: 列任务失败：%s", case.label, scan_errors[id(case)])
                continue
            tasks = tasks_by_case.get(id(case))
            if tasks is None:
                try:
                    tasks = scan_tasks(
                        case.log_source(), options.t_from, options.t_to
                    )
                    if options.px:
                        tasks = [task for task in tasks if task.px == options.px]
                    if options.task_id is not None:
                        tasks = [task for task in tasks if task.task_id == options.task_id]
                except (OSError, TypeError) as exc:
                    failed += 1
                    failed_issues.update(_failed_issue_keys(case, manifest))
                    log.error("错误：%s: 列任务失败：%s", case.label, exc)
                    continue
                tasks_by_case[id(case)] = tasks
            if not tasks:
                if args.all_tasks and not args.telemetry_bulk:
                    failed += 1
                    failed_issues.update(_failed_issue_keys(case, manifest))
                    log.error("错误：%s 里没有可画的任务", case.label)
                    continue
                if options.px:
                    log.info(
                        "提示：%s 里没有可画的任务（--pid %s 过滤后为空），跳过",
                        case.label,
                        options.px,
                    )
                else:
                    log.info("提示：%s 里没有可画的任务，跳过", case.label)
                continue
            for task in tasks:
                job_options = replace(
                    options,
                    task_id=task.task_id,
                    px=task.px,
                    ui_task=str(getattr(task, "entry", "") or ""),
                )
                same_key = [
                    item
                    for item in tasks
                    if item.px == task.px and item.task_id == task.task_id
                ]
                if len(same_key) > 1:
                    # 只有同一个 (px, task_id) 真出现了多次才加实例窗口；单实例保持旧参数与
                    # 因此稳定的 manifest 指纹/文件名。
                    next_instance = instance_window(task, tasks)
                    job_to = options.t_to
                    if next_instance is not None and (
                        job_to is None or next_instance < job_to
                    ):
                        job_to = next_instance
                    job_options = replace(
                        job_options,
                        t_from=task.first_ts or options.t_from,
                        t_to=job_to,
                    )
                jobs.append(
                    (
                        case,
                        job_options,
                        task.entry,
                        task_window(task, tasks),
                    )
                )
        else:
            jobs.append((case, options, "", (None, None)))

    telemetry_shown = 0
    version_skipped = 0
    for case, case_options, task_entry, task_scope in jobs:
        annotation = None
        if args.telemetry:
            annotation = telemetry.annotate(
                case.log_source(),
                index=telemetry_data,
                offline=args.telemetry_offline,
                issue=args.telemetry_issue,
                task_id=case_options.task_id,
                days=args.telemetry_days,
                gap=args.telemetry_gap,
                timeout=args.telemetry_timeout,
            )
            for warning in annotation.warnings:
                log.info("提示：%s: %s", case.label, warning)
            if args.telemetry_only:
                # 预览也只列合条件的：否则 --telemetry-only 与真跑出来的那批对不上
                matches = (
                    [
                        m
                        for m in annotation.matches
                        if version_filter.matches(m.card.release)
                    ]
                    if version_filter is not None
                    else annotation.matches
                )
                print(f"\n== {case.label} ==", file=sys.stdout)
                telemetry.format_matches(matches, sys.stdout)
                telemetry_shown += 1
                continue
            if (
                version_filter is not None
                and annotation.chosen
                and annotation.card is not None
                and not version_filter.matches(annotation.card.release)
            ):
                # 只认「已经确定身份」的包（高置信命中或显式 --telemetry-issue，`chosen` 才非空）：
                # 中/低置信的节点名匹配只进注记，不能凭它把用户点名要画的包丢掉
                log.info(
                    "版本筛选 %s：%s 命中的 %s 是 %s，不在范围内，跳过",
                    version_filter.describe(),
                    case.label,
                    annotation.chosen,
                    label_of(annotation.card.release),
                )
                version_skipped += 1
                continue
            case_options = _with_telemetry(case_options, annotation)
        # 本地 release 辅助：证据包认得出来就换成本地完整日志 + 本地图片（认不出不动）
        assisted = None
        if local is not None:
            task_hint = case_options.task_id
            if (
                task_hint is None
                and annotation is not None
                and annotation.card is not None
            ):
                task_hint = _evidence_task_id(case, annotation.card)[0]
            assisted = _assist_pack(
                case,
                case_options,
                task_hint,
                local,
                label=(
                    annotation.card.short_id
                    if annotation is not None and annotation.card is not None
                    else case.label
                ),
                entry=(
                    f"Task{annotation.card.label}"
                    if annotation is not None
                    and annotation.card is not None
                    and annotation.card.label
                    else ""
                ),
                event_id=(
                    annotation.card.event_id
                    if annotation is not None and annotation.card is not None
                    else ""
                ),
            )
        rendered_ok = False
        rendered_case = case
        rendered_options = case_options
        last_error: Exception | None = None
        for render_case, render_options in (
            [assisted, (case, case_options)] if assisted else [(case, case_options)]
        ):
            try:
                result = run_case(
                    render_case,
                    render_options,
                    outdir=args.outdir,
                    mermaid=args.mermaid,
                    force=args.force,
                    manifest=manifest,
                    vision_override=args.vision,
                    on_error_override=args.on_error,
                    origin="bulk" if args.telemetry_bulk else "case",
                    kept=kept,
                    issue_label=(
                        annotation.card.label
                        if annotation is not None and annotation.card is not None
                        else ""
                    ),
                    issue_title=(
                        annotation.card.title
                        if annotation is not None and annotation.card is not None
                        else ""
                    ),
                )
            except (FileNotFoundError, ValueError, OSError, ModuleNotFoundError) as exc:
                last_error = exc
                if render_case is not case:
                    log.warning(
                        "本地 release 日志画不出流程（%s），改回证据包：%s",
                        case.label,
                        exc,
                    )
                continue
            rendered_ok = True
            rendered_case = render_case
            rendered_options = render_options
            break
        if not rendered_ok:
            failed += 1
            failed_issues.update(_failed_issue_keys(case, manifest, annotation))
            log.error("错误：%s: %s", case.label, last_error)
            continue
        drawn += result is not None
        skipped += result is None
        if annotation is not None and annotation.chosen and annotation.card is not None:
            # 这个任务对应的 issue：现场图统一在画图之后导（遥测优先，日志包兜底）。
            # 兜底用**实际画成的那份**日志包：本地 release 认出来时就是它的 `on_error/`
            scene_sources[annotation.chosen] = (
                annotation.card,
                rendered_case,
                rendered_options,
            )
        else:
            # 没有遥测身份的任务（单包 `--case`、`--all-tasks`、批量里没命中 issue 的任务）：
            # 优先用这次实际贴上的现场图；manifest 跳过 / `--no-thumbs` 时回落到失败事件挑图。
            local_scene_sources.append(
                (
                    rendered_case,
                    rendered_options,
                    task_entry,
                    task_scope,
                    list(result.scene_images) if result is not None else None,
                )
            )
        if result is not None and annotation is not None and annotation.chosen:
            # 这个任务对应的问题号已经被日志包出成完整流程了，概览卡就跳过它
            drawn_issues.add(annotation.chosen)
    overview_drawn = 0
    evidence_drawn = 0
    overview_skipped = 0
    evidence_skipped = 0
    if args.telemetry_bulk:
        if not cards:
            if version_filter is not None:
                log.warning(
                    "版本筛选后没有可画的 issue（%s）：放宽 --telemetry-version 或去掉它再跑。",
                    version_filter.describe(),
                )
            else:
                log.warning(
                    "本地遥测库是空的，没东西可画。若还没配 Sentry CLI，先把 SENTRY_CONFIG_DIR "
                    "指到含可写 cli.db 的目录，再跑 "
                    "`python -m tools.sentry.cli telemetry --refresh`（需联网）。"
                )
        if sentry_down:
            log.info(
                "提示：Sentry 不可用，本次不逐 issue 拉取证据包；本地已有包的照常画，缺包的出概览卡"
            )
        for card in cards:
            if card.short_id in drawn_issues:
                continue  # 已经被日志包出成完整流程了
            scene_sources.setdefault(card.short_id, (card, None, options))
            # 本地没有证据包就自动拉取（离线 / --no-fetch-evidence / Sentry 没登录时跳过）
            if (
                not _has_evidence(card.short_id)
                and args.fetch_evidence
                and not args.telemetry_offline
                and not sentry_down
            ):
                _fetch_evidence(card.short_id)
                fetched.add(card.short_id)
            # 证据包里有日志就画完整流程，不再按标题里有没有 <节点>/<阶段> 挑：
            # 缺后缀只是标题写法（PYTHON-V / PYTHON-11 实测，日志尾部能画出 17 节点流程）。
            # 画不出时才退概览卡：没有日志、尾部解析不出流程、定位不到失败 task（下面两处）。
            ev_case = _evidence_case(card.short_id)
            # 遥测说这个事件带现场图、包里却没有：上次那份没下成（实测 PYTHON-3H 是 SSL 中断），
            # 重拉一次把图补上——否则这张图永远缺着，流程图里也没有现场图可贴。
            # 一轮只重试一次（`fetched`），离线 / --no-fetch-evidence / Sentry 没登录时不试。
            if (
                ev_case is not None
                and card.short_id not in fetched
                and _scene_images_missing(card)
                and args.fetch_evidence
                and not args.telemetry_offline
                and not sentry_down
            ):
                _fetch_evidence(card.short_id, why="遥测说有现场图，本地证据包里没有")
                fetched.add(card.short_id)
                ev_case = _evidence_case(card.short_id)
                if ev_case is not None and _scene_images_missing(card):
                    log.warning(
                        "提示：%s 重拉后仍没有现场图（附件下载失败？），本次按无图处理",
                        card.short_id,
                    )
            # 版本筛选下，本地包可能是这个 issue 早先那次运行的（issue 跨多个版本）：
            # 包内 release 不符就重拉最新事件，重拉不到才退概览卡（见 `_usable_evidence_case`）
            stale_pack = False
            if ev_case is not None and _case_matches_card(ev_case, card) is False:
                allowed, reason = _mismatch_refetch_allowed(
                    card,
                    ev_case,
                    fetch_evidence=args.fetch_evidence,
                    telemetry_offline=args.telemetry_offline,
                    sentry_down=sentry_down,
                    fetched=fetched,
                )
                if allowed:
                    # 包可能是 issue 早先那次运行的旧事件：`evidence` 的增量判据是 event.id，
                    # 普通重拉（不带 --force）就会重下日志；重拉后仍不一致才弃用。
                    _fetch_evidence(
                        card.short_id,
                        why="本地证据包与卡片标题/事件不一致，按最新事件重拉",
                    )
                    fetched.add(card.short_id)
                    ev_case = _evidence_case(card.short_id)
                    if (
                        ev_case is not None
                        and _case_matches_card(ev_case, card) is not False
                    ):
                        log.info(
                            "证据包已按最新事件重拉：%s", card.short_id
                        )
                    else:
                        log.warning(
                            "证据包标题或事件与 %s 不一致，重拉后仍不一致，"
                            "不用于该 issue",
                            card.short_id,
                        )
                        scene_invalidated.add(card.short_id)
                        ev_case = None
                        stale_pack = True
                else:
                    log.info(
                        "证据包标题或事件与 %s 不一致：%s", card.short_id, reason
                    )
                    log.warning(
                        "证据包标题或事件与 %s 不一致，不用于该 issue",
                        card.short_id,
                    )
                    scene_invalidated.add(card.short_id)
                    ev_case = None
                    stale_pack = True
            if ev_case is not None and version_filter is not None:
                ev_case = _usable_evidence_case(
                    card,
                    ev_case,
                    version_filter,
                    allow_fetch=(
                        args.fetch_evidence
                        and not args.telemetry_offline
                        and not sentry_down
                    ),
                )
                stale_pack = ev_case is None
            # 遥测包损坏不能阻断独立本地取证；不使用错配包的 task/version/图片。
            if local is not None and ev_case is None:
                current_event = str(getattr(card, "event_id", "") or "")
                current_label = str(getattr(card, "label", "") or "")
                local_event = local.find_event(
                    current_event, f"Task{current_label}" if current_label else ""
                )
                if local_event is not None:
                    run, local_tid, fail_stamp, local_px = local_event
                    local_case = Case(label=card.short_id, log_path=run.log_path)
                    local_options = replace(
                        options,
                        issue=card.short_id,
                        task_id=local_tid,
                        px=local_px,
                        t_from=None,
                        t_to=fail_stamp,
                        version=None,
                        version_source="",
                        extra_notes=[
                            *options.extra_notes,
                            *((text, "local") for text in run.note_lines()),
                        ],
                    )
                    try:
                        local_result = run_case(
                            local_case,
                            local_options,
                            outdir=args.outdir,
                            mermaid=args.mermaid,
                            force=args.force,
                            manifest=manifest,
                            issue_only=True,
                            stem_extra=f"task{local_tid}",
                            origin="bulk",
                            kept=kept,
                            issue_label=current_label,
                            issue_title=str(getattr(card, "title", "") or ""),
                        )
                    except (FileNotFoundError, ValueError, OSError, ModuleNotFoundError) as exc:
                        log.warning(
                            "当前事件本地日志画不出流程（%s）：%s", card.short_id, exc
                        )
                    else:
                        evidence_drawn += local_result is not None
                        evidence_skipped += local_result is None
                        scene_sources[card.short_id] = (card, local_case, local_options)
                        continue
            if ev_case is not None:
                task_id, task_count = _evidence_task_id(ev_case, card)
                if task_id is None and task_count > 1:
                    log.warning(
                        "证据包里有 %s 个 task，定位不到失败 task（%s），退概览卡",
                        task_count,
                        card.short_id,
                    )
                else:
                    ev_options = replace(
                        options,
                        issue=card.short_id,
                        # 只画失败的那个 task：证据包尾部常连着同一次运行的多个 task
                        # （Train → Escort → Battle → Training），整段画会接成一条链。
                        task_id=task_id,
                        px=None,
                        t_from=None,
                        t_to=None,
                    )
                    dispatcher = _terminal_dispatcher(ev_case, card, task_id)
                    if dispatcher and task_id is not None:
                        stem_extra = f"{dispatcher}_task{task_id}"
                    else:
                        stem_extra = dispatcher
                    # 本地 release 里认得出同一次运行就换成本地完整日志 + 本地图片；
                    # 本地日志画不出就退回证据包（两条路都失败才退概览卡）
                    assisted = _assist_pack(
                        ev_case,
                        ev_options,
                        task_id,
                        local,
                        label=card.short_id,
                        entry=(
                            f"Task{getattr(card, 'label', '')}"
                            if getattr(card, "label", "")
                            else ""
                        ),
                        event_id=getattr(card, "event_id", ""),
                    )
                    rendered_ok = False
                    rendered_case = ev_case
                    rendered_options = ev_options
                    last_error: Exception | None = None
                    for render_case, render_options in (
                        [assisted, (ev_case, ev_options)]
                        if assisted
                        else [(ev_case, ev_options)]
                    ):
                        try:
                            res = run_case(
                                render_case,
                                render_options,
                                outdir=args.outdir,
                                mermaid=args.mermaid,
                                force=args.force,
                                manifest=manifest,
                                vision_override=None,
                                on_error_override=(
                                    render_case.on_error()
                                    if render_case is not ev_case
                                    and _case_matches_card(ev_case, card) is True
                                    else _evidence_on_error_resolver(
                                        card.short_id, card
                                    )
                                ),
                                issue_only=True,
                                stem_extra=stem_extra,
                                origin="bulk",
                                kept=kept,
                                issue_label=getattr(card, "label", ""),
                                issue_title=str(getattr(card, "title", "") or ""),
                            )
                        except (FileNotFoundError, ValueError, OSError, ModuleNotFoundError) as exc:
                            last_error = exc
                            if render_case is not ev_case:
                                log.warning(
                                    "本地 release 日志画不出流程（%s），改回证据包：%s",
                                    card.short_id,
                                    exc,
                                )
                            continue
                        rendered_ok = True
                        rendered_case = render_case
                        rendered_options = render_options
                        evidence_drawn += res is not None
                        evidence_skipped += res is None
                        break
                    if rendered_ok:
                        # 现场图兜底用**实际画成的那份**日志包：本地 release 认出来时是它
                        scene_sources[card.short_id] = (
                            card,
                            rendered_case,
                            rendered_options,
                        )
                        continue
                    # 证据包在但解析不出流程（例如日志尾部没有 pipeline 步骤）：
                    # 退概览卡，而不是把这条 issue 整个丢掉
                    log.warning(
                        "证据包画不出流程（%s），退概览卡：%s",
                        card.short_id,
                        last_error,
                    )
            try:
                res = run_overview(
                    card,
                    outdir=args.outdir,
                    mermaid=args.mermaid,
                    force=args.force,
                    manifest=manifest,
                    no_log_hint=ev_case is None and not stale_pack and not sentry_down,
                    origin="bulk",
                    kept=kept,
                )
            except (OSError, ValueError, OverviewEnvironmentError) as exc:
                failed += 1
                failed_issues.add(card.short_id)
                log.error("错误：%s: %s", card.short_id, exc)
                continue
            overview_drawn += res is not None
            overview_skipped += res is None
            if not any(
                manifest["cases"].get(item, {}).get("issue") == card.short_id
                for item in kept
            ):
                # 这条 issue 这次什么都没画出来（渲染失败 / 缺 Pillow / 证据包画不出流程又退不回卡）：
                # 清理时保住它的旧图——重画失败的那次，目录里那张是唯一还能看的
                failed_issues.add(card.short_id)

    # 现场图：把这**一次画出来的运行**的失败现场复制到 `<outdir>/images/`——锚点是日志里的
    # 失败事件（不是卡片/证据包的最新事件，画的可能是历史那一次）；遥测包里没有对得上的图时
    # 用补充日志包里那张，名字带 `_日志包`。放在所有画图之后统一做：日志包那条分支画完就
    # `continue` 了，导出得等整轮跑完。
    scene_kept: set[str] = set()
    scene_total = 0
    for issue in sorted(scene_sources):
        card, pack_case, scene_options = scene_sources[issue]
        try:
            names = _scene_for(
                card,
                pack_case,
                scene_options,
                args.outdir,
                manifest,
                "bulk" if args.telemetry_bulk else "case",
            )
        except (OSError, ValueError) as exc:
            log.warning("提示：%s 的现场图导出失败（%s），这张不导", issue, exc)
            continue
        scene_kept.update(names)
        scene_total += len(names)

    # 没有遥测身份的任务：优先复制这次实际贴上的现场图；manifest 命中跳过 / `--no-thumbs`
    # 时回落到旧的「失败事件 + select_scene」挑图（避免跳过时一张都没有）。有 issue 身份的
    # 任务已经走上面的 `_scene_for`，不再重复导。
    local_scene_total = 0
    local_scene_kept: set[str] = set()
    for scene_case, scene_options, scene_entry, task_scope, drawn_scene in local_scene_sources:
        entries: list[MediaEntry] = list(drawn_scene or [])
        if not entries:
            event = _failure_event(
                scene_case,
                scene_options,
                window_start=task_scope[0],
                window_end=task_scope[1],
            )
            if event is None:
                continue
            try:
                # 显式 `--on-error` 优先：与 `run_case` 渲染时传给 `render_flow` 的 override
                # 同一个来源，否则流程图上贴了图、输出目录却没有 `images/`。
                scene_source = (
                    args.on_error if args.on_error is not None else scene_case.on_error()
                )
                entries = select_scene(
                    scene_entries(scene_source),
                    event.ts,
                    _failure_node(event),
                    max_gap=MATCH_SECONDS,
                )
            except (OSError, ValueError) as exc:
                log.warning(
                    "提示：本地任务 %s/%s 的现场图导出失败（%s），这张不导",
                    scene_options.px,
                    scene_options.task_id,
                    exc,
                )
                continue
            if not entries:
                continue
        stem = os.path.splitext(
            out_filename(scene_case, scene_options, args.outdir, manifest)
        )[0]
        try:
            names = export_local_scene(
                args.outdir,
                manifest,
                stem=stem,
                entries=entries,
                task_id=scene_options.task_id,
                px=scene_options.px or "",
                entry=scene_entry,
            )
        except (OSError, ValueError) as exc:
            log.warning(
                "提示：本地任务 %s/%s 的现场图导出失败（%s），这张不导",
                scene_options.px,
                scene_options.task_id,
                exc,
            )
            continue
        local_scene_kept.update(names)
        local_scene_total += len(names)

    if scene_total or local_scene_total:
        detail = f"现场图：{scene_total + local_scene_total} 张"
        if local_scene_total:
            detail += f"（本地任务 {local_scene_total} 张）"
        log.info("%s → %s", detail, scene_dir(args.outdir))

    pruned = 0
    pruned_scene = 0
    if args.telemetry_bulk and not args.telemetry_only:
        if args.clean_flow:
            log.info("提示：--clean-flow 已经清空过输出目录，本次不再单独清理")
        elif not args.prune:
            log.info("提示：--no-prune，本次不清理旧产物")
        elif cards and _reconciles_default_outdir(args):
            # 统一由下方对账缓存，不能先按 issue 删除原图和现场图。
            log.debug("默认目录统一对账并缓存旧产物")
        elif cards:
            pruned = prune_artifacts(
                args.outdir,
                manifest,
                kept,
                issues={card.short_id for card in cards},
                failed_issues=failed_issues,
                labels=labels_by_issue,
            )
            if pruned:
                log.info(
                    "清理旧产物：%d 个（不在本次 %d 个 issue 集合内、或已被本次重画取代）",
                    pruned,
                    len(cards),
                )
            pruned_scene = prune_scene(
                args.outdir,
                manifest,
                scene_kept,
                issues={card.short_id for card in cards},
                keep_issues=failed_issues,
                invalidated_issues=scene_invalidated,
            )
            if pruned_scene:
                log.info(
                    "清理旧现场图：%d 张（不在本次 issue 集合内、或已被本次取代）",
                    pruned_scene,
                )
        else:
            # 库是空的 / 版本筛完为空：不能按"空集合"把目录清空，那通常意味着刷新失败或条件写错
            log.info("提示：本次没有可画的 issue，跳过旧产物清理")
        manifest["schema"] = 2
        manifest["signature"] = code_now
        manifest["bulk"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "version_filter": list(args.telemetry_version or []),
            "issues": [card.short_id for card in cards],
            "pruned": pruned,
        }
    # 默认目录：按本轮对账、缓存旧图（保留输入、本轮产物/跳过旧图、失败 issue 旧图、
    # manifest 与对应现场图）。自定义目录不清理；只读预览与 `--no-prune` 已在上面排除。
    reconciled: CleanupResult | None = None
    if _reconciles_default_outdir(args):
        if args.telemetry_bulk and not cards:
            # 空库/版本筛完为空：不能按"空集合"清目录（那通常意味着刷新失败或条件写错）
            log.info("提示：本次没有可画的 issue，跳过默认目录清理")
        elif not args.telemetry_bulk and failed:
            log.info(
                "提示：本轮有 %d 个绘制失败，跳过默认目录清理（保留旧产物）", failed
            )
        elif not args.telemetry_bulk and not kept:
            log.info("提示：本轮没有产出任何产物，跳过默认目录清理（保留旧内容）")
        else:
            target_issues = (
                {card.short_id for card in cards}
                if args.telemetry_bulk
                else set(scene_sources)
            )
            keep_files = artifact_files(args.outdir, kept, manifest)
            if args.telemetry_bulk:
                keep_files |= _failed_issue_files(
                    args.outdir, manifest, failed_issues, labels_by_issue
                )
            keep_images = _keep_scene_images(
                manifest,
                scene_kept=scene_kept,
                local_scene_kept=local_scene_kept,
                failed_issues=failed_issues,
                target_issues=target_issues,
            )
            reconciled = reconcile_outdir(
                args.outdir,
                keep_files=keep_files,
                keep_images=keep_images,
                keep_paths=_reconcile_input_paths(args, cases),
                manifest=manifest,
            )
            log.info(
                "默认输出目录 %s：已清理无关文件 %d 个、无关目录 %d 个（保留本轮产物与输入）",
                args.outdir,
                reconciled.files,
                reconciled.dirs,
            )
    if not args.telemetry_only:
        save_manifest(args.outdir, manifest)
    if args.telemetry_only:
        print(f"\n共 {telemetry_shown} 个证据包（未画图）。")
        return 0
    tail = f"，失败 {failed}" if failed else ""
    parts = [
        f"绘制 {drawn} 个",
        f"跳过 {skipped + evidence_skipped + overview_skipped} 个",
    ]
    if version_skipped:
        parts.append(f"版本筛选排除 {version_skipped} 个")
    if evidence_drawn:
        parts.append(f"证据包流程 {evidence_drawn} 个")
    if overview_drawn:
        parts.append(f"概览 {overview_drawn} 个")
    if pruned:
        parts.append(f"清理 {pruned} 个旧产物")
    if pruned_scene:
        parts.append(f"清理 {pruned_scene} 张旧现场图")
    if reconciled and (reconciled.files or reconciled.dirs):
        parts.append(
            f"默认目录对账清理 {reconciled.files} 个文件、{reconciled.dirs} 个目录"
        )
    if scene_total or local_scene_total:
        parts.append(f"现场图 {scene_total + local_scene_total} 张")
    print(
        f"\n完成：{('，'.join(parts))}{tail}；"
        f"manifest → {os.path.join(args.outdir, MANIFEST_NAME)}"
    )
    return 1 if failed else 0
