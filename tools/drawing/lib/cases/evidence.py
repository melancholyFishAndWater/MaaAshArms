"""证据包搜索与遥测侧取数：`--evidence-dir` 各根下的包、失败 task 定位、证据事件注记。

只回答「这个 issue 的包在哪、对应哪次运行、哪个 task」，画图交给 runner/overview。
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta
from typing import Any

from tools._issue_title import parse_task_title
from tools.drawing.lib.flow_from_log import (
    MediaResolver,
    _is_zip,
    parse_log,
    scan_tasks,
)

from .pack import (
    EVIDENCE_ROOT,
    Case,
    _evidence_manifest,
    _fmt_local,
    _local_time,
    _pack_version,
    _pick_log,
    load_case,
)
from .scene import scene_entries, select_scene
from .version_filter import VersionFilter

log = logging.getLogger("tools.flow_cases")

# 证据包搜索根：`set_evidence_dirs()` 会把用户给的根排到前面、默认根兜底。
# 默认值写在这里（用过的地方读的是本模块的全局变量）：只在 CLI 里靠 `set_evidence_dirs()`
# 赋值的话，任何在它之前调用搜索的路径都会 `NameError`（实测直接调 `_evidence_case()`）。
_EVIDENCE_DIRS: list[str] = [EVIDENCE_ROOT]


def _title_task_label(title: str) -> str:
    """提取标题中的任务 label，不把 node/stage 后缀当成标题身份。

    解析统一走 `tools._issue_title.parse_task_title`（与 `IssueCard.label` 同一份实现）；
    非 Maa 任务标题（`System.Net…` 等）保留"拿原文比较"的旧行为，返回原文 strip。
    """
    text = str(title or "").strip()
    task, _node, _stage = parse_task_title(text)
    return task or text


def _case_matches_card(case: Case, card: Any) -> bool | None:
    """证据包与卡片身份一致才可用于该 issue；缺失旧字段保守兼容。"""
    manifest = _evidence_manifest(case)
    issue = manifest.get("issue") or {}
    event = manifest.get("event") or {}
    if not isinstance(issue, dict) or not isinstance(event, dict):
        return None
    pack_title = _title_task_label(str(issue.get("title") or ""))
    card_title = _title_task_label(str(getattr(card, "title", "") or ""))
    pack_label = str(getattr(card, "label", "") or "").strip()
    if pack_title and pack_label and pack_title != pack_label:
        return False
    if pack_title and card_title and pack_title != card_title:
        return False
    event_id = str(event.get("id") or "").strip()
    card_event_id = str(getattr(card, "event_id", "") or "").strip()
    if event_id and card_event_id and event_id != card_event_id:
        return False
    if not pack_title or not card_title or not event_id or not card_event_id:
        return None
    return True


def _evidence_on_error(short_id: str, card: Any = None) -> list[str]:
    """返回能证明属于当前卡片 event 的附件；带卡片时拒绝任意历史图。"""
    for cand in _evidence_candidates(short_id):
        case = Case(label=short_id, root=cand)
        manifest = _evidence_manifest(case)
        event = manifest.get("event") or {}
        if card is None:
            # 保留无卡片调用的旧行为，仅供显式单包兼容路径使用。
            base = os.path.join(cand, "on_error")
            pngs = [
                os.path.join(dirpath, name)
                for dirpath, _dirs, files in os.walk(base)
                for name in files
                if name.lower().endswith(".png")
            ]
            if pngs:
                return sorted(pngs)[:4]
            continue
        if _case_matches_card(case, card) is not True:
            continue
        event_id = str(getattr(card, "event_id", "") or "").strip()
        if (
            not event_id
            or not isinstance(event, dict)
            or str(event.get("id") or "") != event_id
        ):
            continue
        events = manifest.get("events")
        paths: list[str] = []
        if isinstance(events, list):
            for item in events:
                if (
                    isinstance(item, dict)
                    and str(item.get("event_id") or "") == event_id
                ):
                    paths.extend(
                        x for x in item.get("images", []) if isinstance(x, str)
                    )
        # 有卡片但没有 events 清单时，不能把 written.images 中的历史图归给最新事件。
        if not isinstance(events, list):
            continue
        pack_dir = (
            os.path.dirname(cand)
            if os.path.basename(os.path.normpath(cand)) == "debug"
            else cand
        )
        base = os.path.realpath(os.path.join(cand, "on_error"))
        result: list[str] = []
        for rel in paths:
            path = os.path.realpath(os.path.join(pack_dir, rel))
            try:
                inside = os.path.commonpath([base, path]) == base
            except ValueError:
                inside = False
            if inside and os.path.isfile(path) and path.lower().endswith(".png"):
                result.append(path)
        if result:
            return sorted(set(result))[:4]
    return []


def _evidence_on_error_resolver(short_id: str, card: Any) -> MediaResolver:
    """返回只含当前 event 已核验附件的 resolver；无证据时返回空 resolver。"""
    members = []
    for path in _evidence_on_error(short_id, card):
        with open(path, "rb") as handle:
            members.append((path, handle.read()))
    return MediaResolver(members=members)


def _evidence_scene(
    short_id: str,
    when: datetime | None = None,
    node_name: str = "",
    max_gap: float | None = None,
    card: Any = None,
) -> list[str]:
    """从当前 event 的已证明附件中再按失败时刻挑图。"""
    paths = _evidence_on_error(short_id, card)
    if not paths:
        return []
    entries: list[tuple[datetime, str, Any]] = []
    for path in paths:
        parent = os.path.dirname(path)
        entries.extend(item for item in scene_entries(parent) if item[2].path == path)
    picked = select_scene(entries, when, node_name, max_gap=max_gap)
    return [entry.path for entry in picked if entry.path]


def _scene_images_missing(card: Any) -> bool:
    """遥测说这个事件带现场图、本地证据包里却没有——通常意味着**上次下载失败了**。

    实测 `PYTHON-3H`：`attachment_status=attached`、附件 914 KB，而包里只有 `maafw.log`，
    清单 `written.attachment_failed` 记着 `SSL: UNEXPECTED_EOF_WHILE_READING`。`evidence` 的增量
    判据是"这个 run 的图在不在磁盘上"，所以重跑一次就会重试失败的那份；不重试的话这张图永远
    缺着，流程图里也永远没有现场图。
    """
    if str(getattr(card, "attachment_status", "") or "") != "attached":
        return False
    return not _evidence_on_error(card.short_id, card)


def set_evidence_dirs(dirs: list[str] | None) -> None:
    """设置证据包搜索目录：用户给的在先，默认 `temp/evidence` 兜底，重复的去掉。

    **就地改**这个列表、不重新赋值：`cases` 包把它导出给外部（`flow_cases._EVIDENCE_DIRS`），
    重新绑定会让导入方一直看到旧的那份。
    """
    ordered: list[str] = []
    for item in [*(dirs or []), EVIDENCE_ROOT]:
        path = os.path.abspath(os.path.expanduser(item))
        if path not in ordered:
            ordered.append(path)
    for path in dirs or []:
        full = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(full):
            log.warning("--evidence-dir 不存在，跳过：%s", path)
    _EVIDENCE_DIRS[:] = ordered


def _candidates_in(root: str, short_id: str) -> list[str]:
    """这个根下属于该 issue 的候选包目录。

    三种布局都认：`<根>/<问题号>/debug`（`evidence` 命令的标准产出）、`<根>/<问题号>/`
    直接放日志、以及根目录名本身就是问题号（`--evidence-dir D:/下载/PYTHON-2T`）。
    """
    out: list[str] = []
    for cand in (
        os.path.join(root, short_id, "debug"),
        os.path.join(root, short_id),
    ):
        if os.path.isdir(cand) and cand not in out:
            out.append(cand)
    if os.path.isdir(root) and os.path.basename(os.path.normpath(root)) == short_id:
        if root not in out:
            out.append(root)
    return out


def _zips_in(root: str, short_id: str) -> list[str]:
    """这个根下文件名带问题号的归档；多卷按名字排序一起给（`load_case` 认多卷）。

    问题号按完整 token 匹配：`PYTHON-1` 不能命中 `PYTHON-10-part01.zip`。
    """
    if not os.path.isdir(root):
        return []
    pattern = re.compile(rf"(?<![0-9A-Za-z]){re.escape(short_id)}(?![0-9A-Za-z])")
    return [
        os.path.join(root, name)
        for name in sorted(os.listdir(root))
        if pattern.search(name)
        and os.path.isfile(os.path.join(root, name))
        and _is_zip(os.path.join(root, name))
    ]


def _evidence_candidates(short_id: str) -> list[str]:
    """所有证据根下的候选包目录（搜索顺序：先给的根在前，默认根在最后）。"""
    return [cand for root in _EVIDENCE_DIRS for cand in _candidates_in(root, short_id)]


def _evidence_case(short_id: str) -> Case | None:
    """这个 issue 有本地证据包时，构造可画的 Case（按 `--evidence-dir` 的先后找）。

    每个根内先看目录（标准 / 扁平布局），再看文件名带问题号的归档；**同一个根**里
    目录优先。这是批量出图「未命中日志包」时的**完整**来源：证据包里就是那次运行的
    `maafw.log` 尾部 + `on_error/` 现场图，足够画真实流程图。
    """
    for root in _EVIDENCE_DIRS:
        for cand in _candidates_in(root, short_id):
            try:
                return load_case([cand])
            except (FileNotFoundError, ValueError):
                continue
        zips = _zips_in(root, short_id)
        if zips:
            try:
                return load_case(zips)
            except (FileNotFoundError, ValueError):
                continue
    return None


def _has_evidence(short_id: str) -> bool:
    """本地有没有这个 issue 的**日志**。

    只看目录在不在不够：证据包可能只有 `on_error/` 没有 `maafw.log`，那种情况也算"本地没有
    日志"，应该尝试拉取。
    """
    for root in _EVIDENCE_DIRS:
        for cand in _candidates_in(root, short_id):
            try:
                if _pick_log(cand):
                    return True
            except OSError:
                continue
        if _zips_in(root, short_id):
            return True
    return False


# 候选 task 的活动区间与失败时刻比对时的余量：失败前 2 分钟、失败后 30 分钟之内都算"这次运行"
TASK_TIME_SLACK_BEFORE = timedelta(minutes=2)
TASK_TIME_SLACK_AFTER = timedelta(minutes=30)


def _task_window(parsed: Any, task_id: int) -> tuple[datetime, datetime] | None:
    """这个 task 在日志里的活动区间：`Node.NextList` 记录的首末，没有就退回步骤时间。"""
    lo = [
        stat.first_ts
        for (tid, _name), stat in parsed.nextlist_stats.items()
        if tid == task_id and stat.first_ts is not None
    ]
    hi = [
        stat.last_ts
        for (tid, _name), stat in parsed.nextlist_stats.items()
        if tid == task_id and stat.last_ts is not None
    ]
    if not lo or not hi:
        lo = [s.ts for s in parsed.steps if s.task_id == task_id]
        hi = list(lo)
    if not lo or not hi:
        return None
    return min(lo), max(hi)


def _matches_failure_time(parsed: Any, task_id: int, fail_ts: datetime | None) -> bool:
    """候选 task 的活动区间对不对得上证据包那次失败的时刻。

    一条 trace 里同一个任务常跑多次（重开一局、或者后面又来一遍），只按入口名认会挑到
    **之后**那次（实测 PYTHON-33 的日志里 14:05 又跑了一次 `TaskFeidu`，而失败发生在
    14:00）。拿不到失败时刻或窗口时放行，不猜。
    """
    if fail_ts is None:
        return True
    window = _task_window(parsed, task_id)
    if window is None:
        return True
    lo, hi = window
    return lo - TASK_TIME_SLACK_BEFORE <= fail_ts <= hi + TASK_TIME_SLACK_AFTER


def _evidence_task_id(case: Case, card: Any) -> tuple[int | None, int]:
    """在证据日志里定位这个 issue 的失败 task，返回 `(task_id, 日志里的 task 数)`。

    证据包的日志与 Sentry 卡片不一定来自同一次运行（实测 PYTHON-2S 的日志是 11-02、
    卡片最新事件是 11-04，`failure_task_id` 在日志里根本不存在）。所以不能只看
    `card.failure_task_id`，依次尝试：

    1. 卡片、证据包清单里的 `failure_task_id` 确实在日志的任务列表里 → 用它；
    2. 失败节点名（`card.node_name`）出现在哪个 task 的步骤里 → 用那个 task；
    3. 任务入口名（`card.label` → `Task<label>`）出现在步骤或 `Node.NextList` 派发者里 →
       用那个 task。**任务级失败**（标题只有任务名，如 `Maa task failed: Replays`）只能靠它：
       这类失败既没有 `failure_task_id` 也没有节点名，而一条 trace 里常挂着好几个 issue
       （实测 PYTHON-V 与 Escort/Entrust/Training 共用一条 trace，不按入口名认就把整段日志
       画成了同一个运行里第一个失败的 Escort）。同一入口跑过多次时，还要对得上清单里那次
       失败的时刻（见 `_matches_failure_time`）；
    4. 清单里的 `failure_task_id` 不在任务列表里（Sentry 只留日志尾部，那个 task 的
       `node done` 行被截掉了）→ 仍然用它。判据是 `scan_tasks()` 只认 `node done`，
       而 `--task-id` 还能靠失败事件的活动区间定位（实测 PYTHON-2P 的包只剩 5 个 task、
       失败那个不在里面，按清单里的 200000058 仍画出 45 步 9 轮）。卡片的 id 不做这一步：
       它属于卡片最新那次事件，不是这个包里的运行。
    5. `failure_task_id` 为 null 时，用清单 `events[].task_id`（只认 `event.id` 对应的那条）；
       MaaFwApp 的证据包常这样（实测 PYTHON-6M：`event.failure_task_id=null`，
       `events[0].task_id=200000072`）。
    6. 日志没有 `task start` / `node done` 时，用 `task end` 的 `entry` 匹配卡片 JSON 的 `label`
       （实测 PYTHON-6M 的 `task end` 是 `entry=TaskFactory, task_id=200000072`）。

    都定位不到返回 `(None, 任务数)`，调用方在多于一个 task 时据此退概览卡。**任务数取日志里
    出现过的全部 task id**（node done、`Node.NextList`、task end 三处的并集）：只看 node done
    会把"一条 trace 跑了 8 个任务"误判成"只有一个任务"，于是把整段日志当成它（实测 PYTHON-V）。
    """
    log_source = case.log_source()
    try:
        tasks = scan_tasks(log_source, None, None)
    except (OSError, TypeError):
        tasks = []
    ids = {t.task_id for t in tasks}
    manifest = _evidence_manifest(case)
    event = manifest.get("event") or {}
    pack_task = event.get("failure_task_id")
    if not isinstance(pack_task, int):
        pack_task = None
    # `failure_task_id` 只在部分客户端 / 事件里存在；MaaFwApp 的证据包经常把它留成 null，
    # 但同一事件的 `events[].task_id` 仍然是有的（PYTHON-6M：event=null，events[0]=200000072）。
    # 只取与清单 `event.id` 对应的那条，避免拿历史事件的 task 号。
    event_tasks: list[int] = []
    manifest_events = [
        item for item in (manifest.get("events") or []) if isinstance(item, dict)
    ]
    event_id = str(event.get("id") or "")
    matched_events = [
        item
        for item in manifest_events
        if event_id and str(item.get("event_id") or "") == event_id
    ]
    if not matched_events and len(manifest_events) == 1:
        matched_events = manifest_events
    for item in matched_events:
        tid = item.get("task_id")
        if isinstance(tid, int):
            event_tasks.append(tid)
    for wanted in (card.failure_task_id, pack_task, *event_tasks):
        # 快路径：node done 的任务列表里就有它，不用再解析整份日志
        if wanted is not None and wanted in ids:
            return wanted, len(ids)

    try:
        parsed = parse_log(log_source, None, None, None, False)
    except (OSError, TypeError, ValueError):
        parsed = None
    known: set[int] = set(ids)
    if parsed is not None:
        known |= {tid for (tid, _name) in parsed.nextlist_stats if tid is not None}
        known |= {e.task_id for e in parsed.events if e.task_id is not None}
        known |= {
            tid
            for _ts, _entry, tid, _ret, _px in parsed.task_ends
            if tid is not None
        }
    task_count = len(known) or len(ids)
    fail_ts = _local_time(str(getattr(card, "received", "") or "")) or _local_time(
        str(event.get("received") or "")
    )

    if parsed is not None:
        for wanted in (card.failure_task_id, pack_task, *event_tasks):
            if wanted is not None and wanted in known:
                return wanted, task_count
        if card.node_name:
            hits = [
                s.task_id
                for s in parsed.steps
                if s.name == card.node_name and s.task_id is not None
            ]
            hits = [tid for tid in hits if _matches_failure_time(parsed, tid, fail_ts)]
            if hits:
                return hits[-1], task_count
        if card.label:
            entry = f"Task{card.label}"
            step_hits = [
                s.task_id
                for s in parsed.steps
                if s.name == entry and s.task_id is not None
            ]
            step_hits = [
                tid for tid in step_hits if _matches_failure_time(parsed, tid, fail_ts)
            ]
            if step_hits:
                return step_hits[-1], task_count
            nl_hits = [
                tid
                for (tid, name) in parsed.nextlist_stats
                if name == entry and tid is not None
            ]
            nl_hits = [
                tid for tid in nl_hits if _matches_failure_time(parsed, tid, fail_ts)
            ]
            if nl_hits:
                # 同一入口可能跑过多次（重开一局），失败是最后那次
                best = max(
                    nl_hits,
                    key=lambda tid: parsed.nextlist_stats[(tid, entry)].first_ts
                    or datetime.min,
                )
                return best, task_count
        if card.label:
            # 没有 `task start` / node done 的截断包：`task end` 仍带 `entry`，用它认任务。
            # PYTHON-6M 就是 0 条 node done、failure_task_id=null，只有 task end 200000072。
            terminal_hits = [
                (ts, tid)
                for ts, entry, tid, _ret, _px in parsed.task_ends
                if (entry[4:] if entry.startswith("Task") else entry) == card.label
            ]
            if terminal_hits:
                return max(terminal_hits, key=lambda item: item[0])[1], task_count
    if card.label:
        want = card.label
        for task in tasks:
            entry = task.entry or ""
            norm = entry[4:] if entry.startswith("Task") else entry
            if norm == want:
                return task.task_id, task_count
    if pack_task is not None:
        return pack_task, task_count
    return None, task_count


def _evidence_event_note(case: Case) -> tuple[str, str] | None:
    """遥测证据包 `evidence.json` 里的 `event.id` / 运行时间，画到图上注明用的是哪次运行。"""
    event = _evidence_manifest(case).get("event") or {}
    eid = str(event.get("id") or "")
    received = str(event.get("received") or "")
    if not eid and not received:
        return None
    when = _fmt_local(received) if received else "?"
    return (f"遥测证据事件：{eid or '?'}（{when}）", "version")


def _in_default_evidence_root(case: Case) -> bool:
    """这个包是不是 `evidence` 命令自己落的（`temp/evidence` 下）。

    `--evidence-dir` 指过来的包重拉也改不到它（`evidence` 只往 `temp/evidence` 写），
    所以那种包版本不符时不要去拉，直接说清。
    """
    if not case.root:
        return False
    pack_dir = os.path.dirname(os.path.abspath(case.root))
    root = os.path.abspath(EVIDENCE_ROOT)
    return os.path.normcase(pack_dir).startswith(os.path.normcase(root) + os.sep)


def _usable_evidence_case(
    card: Any,
    case: Case,
    version_filter: VersionFilter,
    *,
    allow_fetch: bool,
) -> Case | None:
    """版本筛选下这个证据包还能不能用：包内 release 不在范围内时先按最新事件重拉。

    `evidence` 是增量的：清单里的 `event.id` 与 issue 最新事件不同才会重下日志
    （`collect()` 的 `reused` 判据），所以重拉能把包换到筛选对应的那次运行。
    重拉不了（离线 / `--no-fetch-evidence`）或重拉后仍不符 → 返回 None（调用方退概览卡），
    而不是拿旧版本的日志画一张"看起来是筛选结果"的图（ISSUES：PYTHON-V 的包是
    beta.52、筛的是 >=beta.68，图上的注记却写着 beta.52）。

    清单里没有 `event.release`、日志里也没有「资源版本」行时判不了版本，照用并提示一次。
    """
    version = _pack_version(case)
    if version is None:
        log.info(
            "提示：%s 的证据包里没有版本记录（清单 release / 日志「资源版本」都没有），"
            "版本判不了，照画",
            card.short_id,
        )
        return case
    if version_filter.matches(version):
        return case
    event = _evidence_manifest(case).get("event") or {}
    log.info(
        "版本筛选 %s：%s 的本地证据包是 %s（事件 %s），不在范围内",
        version_filter.describe(),
        card.short_id,
        version,
        event.get("id") or "?",
    )
    if not allow_fetch:
        log.info("离线或没开 --fetch-evidence，不重拉：这个包不用来画流程，退概览卡")
        return None
    if not _in_default_evidence_root(case):
        log.info(
            "包不在 %s 下（--evidence-dir 给的），重拉改不到它：退概览卡", EVIDENCE_ROOT
        )
        return None
    _fetch_evidence(
        card.short_id, why=f"本地证据包是 {version}，不在筛选范围，按最新事件重拉"
    )
    refreshed = _evidence_case(card.short_id)
    new_version = _pack_version(refreshed) if refreshed is not None else None
    if refreshed is not None and (
        new_version is None or version_filter.matches(new_version)
    ):
        log.info("证据包已更新到 %s：%s", new_version or "未知版本", card.short_id)
        return refreshed
    log.warning(
        "重拉后证据包仍是 %s，不用它画流程（退概览卡）：%s",
        new_version or "未知版本",
        card.short_id,
    )
    return None


def _terminal_dispatcher(case: Case, card: Any, task_id: int | None) -> str:
    """终端失败是 `BaseTaskStopError` 时，取 `BaseErrorNext` 的派发者（本次失败的上游环节）。

    同一个 issue 的不同运行/任务里，`BaseErrorNext` 的派发者可能不同（ISSUES #3 的
    `EscortClickOk` / `EscortEnterHome`）；拿它当文件名后缀，把不同上游分桶、互不覆盖。
    """
    if card.node_name != "BaseTaskStopError":
        return ""
    try:
        parsed = parse_log(case.log_source(), None, None, None, False)
    except (OSError, TypeError, ValueError):
        return ""
    hits = [
        s
        for s in parsed.steps
        if s.name == "BaseErrorNext"
        and s.dispatcher
        and (task_id is None or s.task_id in (None, task_id))
    ]
    return hits[-1].dispatcher if hits else ""


def _fetch_evidence(short_id: str, *, why: str = "本地没有证据包") -> None:
    """调 `evidence` 拉这个 issue 的证据包（联网）；失败只提示，不影响后面画图。

    `why` 说明为什么要拉（本地没有 / 本地包版本不符），原样进日志——两种情况都会走到这里。
    """
    log.info("%s，拉取 %s（evidence）…", why, short_id)
    try:
        from tools.sentry.lib import evidence as evidence_mod

        code = evidence_mod.main(["--issue", short_id])
        if code != 0:
            log.warning("拉取 %s 失败（exit %s），退概览卡", short_id, code)
        else:
            log.info("证据包已拉取：%s", short_id)
    except (ImportError, RuntimeError, OSError) as exc:
        log.warning("拉取 %s 失败：%s，退概览卡", short_id, exc)
