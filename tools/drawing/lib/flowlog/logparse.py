"""把日志读成 `ParsedLog`：行切分、事件匹配（NextList / Recognition / Action /
PipelineNode / 任务起止 / 超时与失败）、仅事件模式的步骤合成、任务扫描。

只做解析，不排版不上色。口径细节（哪些行算步骤、截断怎么记）都写在各函数
与 `Step` 字段上；`--list` 的输出就是本模块的直接结果。"""

from __future__ import annotations


import io
import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .constants import (
    ACTION_FAILED_DEDUP_SECONDS,
    ACTION_FAILED_RE,
    ACTION_RE,
    AGENT_CONNECT_FUNC,
    AGENT_DESTROY_FUNC,
    CUSTOM_NULL_ACT_RE,
    CUSTOM_NULL_RECO_RE,
    INTERNAL_NAME_RE,
    INVALID_RE,
    JUMPBACK_RE,
    LINE_RE,
    NODE_EVENT_RE,
    NODE_DONE_RE,
    NOT_COMPLETED_RE,
    PIPE_FAILED_DETAILS_RE,
    PIPE_FAILED_MARK_RE,
    PIPE_FAILED_NAME_FIELD_RE,
    PIPE_FAILED_NAME_RE,
    PIPE_FAILED_TASK_FIELD_RE,
    RECO_RE,
    RECO_EVENT_CTX_RE,
    RECO_EVENT_ON_RE,
    STOP_ACTION_RE,
    TASKER_TASK_RE,
    TASK_END_RE,
    TASK_START_RE,
    TIMEOUT_RE,
    TRUNCATION_HEADS,
    WALK_RE,
)

from .layout import task_span
from .synthesize import _drop_sub_recognition_attempts, _synthesize_steps
from .agentmark import _mark_agent_missing

from .model import (
    CustomMissing,
    JumpStackEvent,
    NextListStat,
    ParseStats,
    ParsedLog,
    Step,
    _fmt_ts,
    _source_label,
    collect_texts,
    parse_nextlist,
    parse_ts,
    resolve_parent,
    source_kind_of,
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model import Dispatcher


def _open_log_lines(source) -> Iterator[str]:
    """把 stdin / 文本 / 路径三种入参统一成"逐行"。

    判据顺序是 ``read`` 属性 → **存在的文件路径** → 其余当文本：
    前者是文本流（含 StringIO、stdin）；中间那步用 ``os.path.isfile`` 而不是"含不含换行"，
    因为**单行日志正文也不含换行**，按换行判会把它当路径去 ``open()``，
    抛的是 `OSError Invalid argument`（不是 FileNotFoundError），很难看出原因。

    路径写错时会在 ``parse_log`` 的统计里表现为"一行都没匹配上"，
    由 ``describe_empty_window`` 报"既不是文件也不是日志正文"——不再混进"窗口内没有记录"。
    """
    if hasattr(source, "read"):
        for line in source:
            yield line.rstrip("\n")
        return

    if isinstance(source, os.PathLike):
        source = os.fspath(source)
    if not isinstance(source, str):
        raise TypeError(
            f"日志入参只接受路径、文本或文本流，收到 {type(source).__name__}"
        )

    if os.path.isfile(source):
        with open(source, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                yield line.rstrip("\n")
        return

    # 不是已存在的文件 → 当日志正文。路径写错时会在下面"窗口内没有解析到任何节点执行记录"
    # 那一步报出来，比 open() 的 Errno 22 可读。
    for line in io.StringIO(source):
        yield line.rstrip("\n")


def _read_lines(source: Any, stats: ParseStats) -> list[str]:
    """读全部行；时间戳回跳就直接把行按时间重排。

    为什么要读全量与重排：`--from/--to` 原来是"遇到第一条晚于 --to 的行就 break"，
    这在按时间追加的 maafw.log 上没问题；但 Explore 导出的 CSV 是**分块拼接**的，
    块与块之间时间会回跳，于是窗口里的记录（实测 11 步 + 30 条识别）全被跳过，
    还报成"窗口内没有解析到任何节点执行记录"。
    排序只按时间戳、稳定排序，未带时间戳的行排在末尾（它们本来也会被跳过），
    与手工"先排序再喂工具"的结果逐字段一致。
    """
    lines: list[str] = []
    keys: list[datetime | None] = []
    last: datetime | None = None
    for raw in _open_log_lines(source):
        lines.append(raw)
        m = LINE_RE.match(raw.rstrip("\n"))
        ts = parse_ts(m.group("ts")) if m else None
        keys.append(ts)
        if ts is not None:
            if last is not None and ts < last:
                stats.out_of_order += 1
            if last is None or ts > last:
                last = ts
    if stats.out_of_order:
        order = sorted(
            range(len(lines)),
            key=lambda i: (keys[i] is None, keys[i] or datetime.min, i),
        )
        lines = [lines[i] for i in order]
    return lines


def _count_truncated(
    msg: str, stats: ParseStats, line_px: str, target_px: str | None
) -> None:
    """行首对上了但整条对不上 → 导出按字节裁过，这条记录读不出来。"""
    for head, pattern in TRUNCATION_HEADS:
        if head in msg and not pattern.search(msg):
            stats.truncated_skipped += 1
            if head == "reco [result=" and (
                target_px is None or line_px == target_px
            ):
                stats.reco_truncated_skipped += 1
            return


_OVERRIDE_MARKS = ('"pipeline_override":', "[pipeline_override=")


def _override_names(msg: str) -> set[str]:
    """从运行期覆写事件的日志行里取出被覆写的节点名（解析不出就返回空集，不猜）。

    agent 的 `BaseErrorNext`（`agent/shared/generic.py:BaseErrorNextReco`）在同一个 next 连续
    10 轮没命中时会调 `context.override_pipeline()`，建出 `<父节点>ErrorNext` 并把父节点的
    `next` 改成它。这个节点只存在于**运行期**，`assets/resource/pipeline/` 里永远没有它，
    所以「疑似过时」不能把它当成"已改名/删除"（实测 `EscortEnterAcceptErrorNext`）。

    框架会把覆写内容原样打进日志，两种写法都见过：
    `handle_context_override_pipeline … [req={…"pipeline_override":{…}}]`、
    `Context::override_pipeline … [pipeline_override={…}]`。导出裁过的行解析不出就跳过。
    """
    start = -1
    if "override" not in msg:
        # 快筛：绝大多数行没有覆写，别对它们做两次 find + JSON 括号扫描
        return set()
    for mark in _OVERRIDE_MARKS:
        at = msg.find(mark)
        if at >= 0:
            start = at + len(mark)
            break
    if start < 0:
        return set()
    text = msg[start:].lstrip()
    if not text.startswith("{"):
        return set()
    depth = 0
    in_string = False
    escaped = False
    end = -1
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                break
    if end < 0:
        return set()
    try:
        data = json.loads(text[:end])
    except ValueError:
        return set()
    # 内部识别与内部动作（`recognition/OCR/<uuid>`、`action/Swipe/<uuid>`）是 MFA 自己建的，
    # 不在 pipeline JSON 里，也不能算"运行期合成"的 pipeline 节点——一律剔掉，免得把
    # missing/synthesized 搅浑（顺带让这份名字集合不掺 uuid）
    return {
        key
        for key, value in data.items()
        if isinstance(value, dict)
        and not INTERNAL_NAME_RE.match(key)
        and not key.startswith(("recognition/", "action/"))
    }


_PARSE_CACHE: dict[tuple, ParsedLog] = {}
_PARSE_CACHE_MAX = 4
# 只缓存 16 MB 以内的日志：`cases` 批量时同一份**证据包日志**会被 `_evidence_task_id`、
# `_terminal_dispatcher`、`render_flow` 各解析一次；本地 `--case` 画历史运行时还要再解析一次
# 来定"失败在哪一刻"。缓存里只存解析结果（不含日志正文），15.5 MB 的日志解析出来也就几千个
# `Step`，占用与体积无关；用 `_PARSE_CACHE_MAX_STEPS` 再兜一道，别让满屏 reco 的日志吃内存。
_PARSE_CACHE_MAX_BYTES = 16 * 1024 * 1024
_PARSE_CACHE_MAX_STEPS = 20000


def _parse_cache_key(
    path: Any,
    t_from: datetime | None,
    t_to: datetime | None,
    task_id: int | None,
    keep_internal: bool,
    px: str | None,
) -> tuple | None:
    """同一份日志 + 同样参数只解析一次：给出缓存键；不能缓存时返回 None。

    只认**文件路径**输入（正文/文本流每次都可能不同），并且按 `mtime + 大小` 认身份——
    日志被轮转或重写后键就变了，不会拿到旧结果。

    **返回的 `ParsedLog` 在进程内是共享的**：调用方只读；要就地改先 `copy.deepcopy`。
    """
    if not isinstance(path, str) or not os.path.isfile(path):
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    if stat.st_size > _PARSE_CACHE_MAX_BYTES:
        return None
    return (
        os.path.abspath(path),
        stat.st_mtime_ns,
        stat.st_size,
        t_from,
        t_to,
        task_id,
        keep_internal,
        px,
    )


def parse_log(
    path,
    t_from: datetime | None,
    t_to: datetime | None,
    task_id: int | None,
    keep_internal: bool,
    px: str | None = None,
) -> ParsedLog:
    """解析日志。`path` 可以是文件路径、日志正文，或任何可逐行的文本流。

    全量读入（不再在第一条晚于 `--to` 的行上提前结束），时间戳回跳时先按时间重排行；
    `steps` 为空而 `attempts` 非空时，用识别记录合成步骤（"仅事件模式"）。

    同一份**文件**日志配同样参数时，进程内复用上一次的结果（见 `_parse_cache_key`）。
    """
    cache_key = _parse_cache_key(path, t_from, t_to, task_id, keep_internal, px)
    if cache_key is not None and cache_key in _PARSE_CACHE:
        return _PARSE_CACHE[cache_key]
    out = ParsedLog()
    out.target_px = px
    stats = out.stats
    stats.source_kind = source_kind_of(path)
    stats.source_name = _source_label(path)
    target_px = px  # 过滤条件：只取这个进程；None = 全文
    # 键带进程号：reco_id / action_id 是**每个进程各自**的计数器，一个装了多次运行的
    # maafw.log 里会重复（本机实测 930 个 reco_id 有 142 个重复，全部跨进程）。
    # 只按 id 作键会把别的运行的识别结果贴到这一步上。
    recl_by_id: dict[tuple[str, int], dict] = {}
    act_by_id: dict[tuple[str, int], dict] = {}
    # 派发者（`[cur_node_=X]`）同样按进程存：多会话日志里两个进程都会写这种行
    # （本机 maafw.log 是 106 / 248 条），共用一个变量会让别的进程的派发者粘到本进程的步骤上，
    # 进而把 roles() → 分轮算错。
    dispatcher_by_px: dict[str, str] = {}
    task_names: dict[tuple[str, int], str] = {}
    # 解析到当前这一行时正在跑哪个 task：`task start` 记下、`task end` 清掉。
    # 只给框架级失败事件（自己不带 task_id）判断父节点用——它们的 task_id 必须留空，
    # 否则 parse_log() 末尾那段区间过滤会把别的运行的失败事件一起收进来。
    # 用单元列表而不是裸变量：`event_step()` 闭包要读它，裸变量在循环里赋值会被当成循环变量捕获。
    active_task: dict[str, int | None] = {}
    # 父节点：`Node.NextList.*` 记录的 (派发者, 候选表)。与 `[cur_node_=X]` 不同，这类记录**带 task_id**，
    # 所以按 task 归属而不是按进程——MFA 侧发事件、agent 进程写 node done，天然跨进程。
    nextlists: list[Dispatcher] = []
    # `Node.Action.Failed` 同一事件会有两条通知（MFA 进程 + agent 进程，相差 1 ms），
    # 按 (节点, task, action_id, 动作名) 记最后一次的时间做去重，否则一张图会画出两个同样的失败框。
    seen_action_failed: dict[tuple[str, int | None, int | None, str], datetime] = {}
    # 终止失败归集（见 parse_log 末尾）：
    #   pipeline_failures = 全部 Node.PipelineNode.Failed，元素是 (ts, 节点名, task_id, 进程)；
    #   task_failed = 任务确实终止失败的时刻，元素是 (ts, task_id, 进程)。
    pipeline_failures: list[tuple[datetime, str, int | None, str]] = []
    task_failed: list[tuple[datetime, int | None, str]] = []
    # `Node.Recognition.Succeeded/Failed` 事件总线记录：OnEventNotify 优先，ctx_event_sink 兜底。
    # 除 --list-reco 兜底外，还用于关联 StopTask 反转后的最终识别结果。
    event_reco_on: list[Step] = []
    event_reco_ctx: list[Step] = []
    stops: dict[tuple[str, int, int], Step] = {}
    # jumpback_stack：`push/pop jumpback_stack` 行没有 task_id，只能在读入顺序里按
    # (Px, Tx) 的栈状态演算；栈深挂到它前面刚完成的那个 node done 上。
    stack_frames: dict[tuple[str, str], list[str]] = {}
    last_stack_step: dict[tuple[str, str], Step] = {}

    def attach_parent(step: Step, px: str, *, allow_walk: bool = True) -> Step:
        """给一步贴上父节点与候选表；三层退回，取不到就留空（图上写"未记录"）。

        这里只贴，不记账：`--task-id` 会把别的任务的步骤滤掉，父节点覆盖率的账要等滤完再算
        （见 `parse_log()` 末尾），否则图上会报"79 步的父节点没找到"而图里其实只有 18 步。
        """
        step.px = px
        record, _gap = resolve_parent(
            nextlists,
            step.task_id if step.task_id is not None else active_task.get(px),
            step.name,
            step.ts,
        )
        if record is not None:
            step.dispatcher = record.name
            step.candidates = list(record.candidates)
            step.jumps = list(record.jumps)
            step.parent_source = "nextlist"
            return step
        walk = dispatcher_by_px.get(px, "")
        if allow_walk and walk and step.task_id is not None:
            # 只给**知道是哪个 task** 的步骤用这条退回：`[cur_node_=X]` 是"本进程当前在走谁的表"这个
            # 全局状态，而识别记录（`reco` 行）没有 task_id，直接套会把别的任务的派发者粘上来。
            step.dispatcher = walk
            step.parent_source = "walk"
            return step
        entry = task_names.get(
            (px, step.task_id if step.task_id is not None else -1), ""
        )
        if entry:
            step.dispatcher = entry
            step.parent_source = "entry"
            return step
        step.parent_source = "none"
        return step

    def event_step(
        ts: datetime,
        name: str,
        action: str,
        node: str | None,
        task_ref: int | None = None,
        *,
        kind: str = "event",
        completed: bool = False,
        px: str = "",
        task_id: int | None = None,
    ) -> Step:
        """框架级事件也认一次父节点。

        `invalid node id` / `node not completed` 这几条事件自己不带 task_id，但 `action` 里就是出问题的
        节点名（`[node.name=X]`），而它刚跑完、多半在 `Node.NextList` 记录里出现过（实测
        `node not completed [node.name=TrainingUpdateBattleWin]` 落在 `BattleWinSuccess -> [TrainingUpdateBattleWin]`
        之后 0.4 s）→ 框里能直接给出派发者与候选表，而不是写"父 未记录"。

        `task_ref` 优先用调用方知道的那个 task（`task end` 那行自带 task_id），否则用**解析到这一行时
        正在跑的那个 task**（`active_task`）。框架级失败事件的 `task_id` 字段仍然留空：`parse_log()`
        末尾的区间过滤靠它把别的运行的失败事件排掉，填上就过滤不掉了。
        `Task timeout` 的 pretask 是**正在跑的那个**节点，还没被选中进候选表，查不到属正常。

        `task_id` 只给**自带 task_id 的事件**用（`Node.Action.Failed` 的 details 里就有）：
        这类事件归属明确，不必退回时间窗，也能被 `--task-id` 精确排掉别的任务。
        """
        step = Step(
            ts=ts,
            name=name,
            completed=completed,
            kind=kind,
            action=action,
            px=px,
            task_id=(
                task_id
                if task_id is not None
                else (task_ref if kind == "task" else None)
            ),
        )
        if node:
            record, _gap = resolve_parent(
                nextlists,
                task_ref if task_ref is not None else active_task.get(px),
                node,
                ts,
            )
            if record is not None:
                step.dispatcher = record.name
                step.candidates = list(record.candidates)
                step.jumps = list(record.jumps)
                step.parent_source = "nextlist"
        return step

    def event_reco_step(
        ts: datetime, status: str, details: dict, px: str
    ) -> Step | None:
        """一条终态识别事件 → `Step`；`reco_details` 提供算法、box 与 detail。"""
        if not isinstance(details, dict):
            return None
        raw = details.get("reco_details")
        if not isinstance(raw, dict):
            return None
        name = str(raw.get("name") or details.get("name") or "")
        if INTERNAL_NAME_RE.match(name) and not keep_internal:
            return None
        rid = details.get("reco_id")
        if not isinstance(rid, int):
            rid = raw.get("reco_id")
        rid = rid if isinstance(rid, int) else None
        task = details.get("task_id")
        task = task if isinstance(task, int) else None
        detail = raw.get("detail")
        texts: list[str] = []
        collect_texts(detail, texts)
        return Step(
            ts=ts,
            name=name,
            completed=status == "Succeeded",
            reco_id=rid,
            task_id=task,
            algorithm=str(raw.get("algorithm") or ""),
            box=raw.get("box"),
            texts=texts,
            kind="hit" if status == "Succeeded" else "miss",
            reco_detail=detail,
            px=px,
        )

    for raw in _read_lines(path, stats):
        m = LINE_RE.match(raw.rstrip("\n"))
        if not m:
            continue
        ts = parse_ts(m.group("ts"))
        stats.lines_total += 1
        if stats.first_ts is None:
            stats.first_ts = ts
        stats.last_ts = ts
        if t_from and ts < t_from:
            continue
        if t_to and ts > t_to:
            continue
        stats.lines_in_window += 1
        line_px = m.group("px")
        line_tx = m.group("tx")
        func = m.group("func")
        msg = m.group("msg")

        # jumpback_stack 的 push/pop：它不构成一步（skip 掉，别让它掉进截断计数），
        # 只改 (Px, Tx) 的栈状态并挂到前面刚完成的 node done 上。
        # 名字取日志原样：`push jumpback_stack: X` 的 X 是刚被 [JumpBack] 候选命中的节点的
        # 派发者（pre_node_name），不是候选自己（见 .agents/maaframework.md 的 jp 栈一条）。
        jm = JUMPBACK_RE.search(msg)
        if jm:
            if target_px is not None and line_px != target_px:
                continue
            action, jname = jm.group(1), jm.group(2)
            out.jump_stack_events.append(
                JumpStackEvent(ts=ts, px=line_px, tx=line_tx, action=action, name=jname)
            )
            frames = stack_frames.setdefault((line_px, line_tx), [])
            last = last_stack_step.get((line_px, line_tx))
            if action == "push":
                frames.append(jname)
                stats.stack_max_depth = max(stats.stack_max_depth, len(frames))
                if last is not None:
                    last.stack_push = jname
                    last.stack_push_depth = len(frames)
            else:
                if frames and frames[-1] == jname:
                    frames.pop()
                else:
                    stats.stack_unmatched += 1
                if last is not None:
                    last.stack_pop = jname
                    last.stack_pop_depth = len(frames)
            continue

        # 运行期覆写建出来的节点（BaseErrorNext 的 `<父节点>ErrorNext`）：只记名字，
        # 「疑似过时」据此把"pipeline 里找不到"的节点分成"合成"与"真的没了"两类。
        # 不 continue：覆写行本身不含步骤，但没有必要改变后续解析的路径
        override_names = _override_names(msg)
        if override_names and (target_px is None or line_px == target_px):
            out.override_nodes.update(override_names)

        # 谁在评估 next 表（父节点 + 候选表）；同时记一份"评估账"——
        # 连续的 failed 就是卡在派发层的证据，见 NextListStat 的注释。
        record = parse_nextlist(msg, ts, line_px)
        if record is not None and (target_px is None or record.px == target_px):
            nextlists.append(record)
            stats.nextlist_seen += 1
            key = (record.task_id, record.name)
            stat = out.nextlist_stats.get(key)
            if stat is None:
                stat = NextListStat(
                    name=record.name, candidates=record.candidates, first_ts=ts
                )
                out.nextlist_stats[key] = stat
            stat.last_ts = ts
            if record.kind == "succeeded":
                stat.succeeded += 1
            elif record.kind == "failed":
                stat.failed += 1
                stat.failed_candidates = record.candidates
            else:
                stat.starting += 1
            continue

        # agent 缺位：Custom 回调没注册（框架打 ERR），以及 agent 客户端的生死
        cm = CUSTOM_NULL_RECO_RE.search(msg)
        if cm and (target_px is None or line_px == target_px):
            out.custom_missing.append(
                CustomMissing(ts, line_px, cm.group("node"), cm.group("reg"), "reco")
            )
            continue
        cm = CUSTOM_NULL_ACT_RE.search(msg)
        if cm and (target_px is None or line_px == target_px):
            out.custom_missing.append(
                CustomMissing(ts, line_px, cm.group("node"), cm.group("reg"), "act")
            )
            continue
        if (target_px is None or line_px == target_px) and func == AGENT_DESTROY_FUNC and "| enter" in msg:
            out.agent_state.append((ts, line_px, False))
            continue
        if (target_px is None or line_px == target_px) and func == AGENT_CONNECT_FUNC and "| leave" in msg:
            out.agent_state.append((ts, line_px, True))
            continue

        # 当前在走谁的 next 表（只知道派发者、不知道候选表，作为退回）
        w = WALK_RE.search(msg)
        if w:
            dispatcher_by_px[line_px] = w.group(1).strip()
            continue

        # 任务起止
        ms = TASK_START_RE.search(msg)
        if ms:
            if target_px is not None and line_px != target_px:
                continue
            try:
                d = json.loads(ms.group(1))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                continue
            key = (line_px, int(d.get("task_id", 0)))
            task_names.setdefault(key, d.get("entry", ""))
            active_task[line_px] = int(d.get("task_id", 0))
            # 新 task 的 jumpback_stack 从空开始（上一个 task 若异常退出，栈可能没清干净）
            stack_frames.pop((line_px, line_tx), None)
            last_stack_step.pop((line_px, line_tx), None)
            entry = d.get("entry", "")
            tid = int(d.get("task_id", 0))
            out.tasks.append((ts, entry, tid, d.get("hash", ""), line_px))
            # 任务起始也算一步：入口那一轮框架合成的自派发（`TaskX -> [TaskX]`）在这里就能标出来
            out.events.append(
                event_step(
                    ts,
                    f"任务开始 {entry}",
                    f"task_id={tid}",
                    entry,
                    tid,
                    kind="task",
                    completed=True,
                    px=line_px,
                )
            )
            continue
        me = TASK_END_RE.search(msg)
        if me:
            if target_px is not None and line_px != target_px:
                continue
            try:
                d = json.loads(me.group(1))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                continue
            ret = me.group(2) == "true"
            tid = int(d.get("task_id", 0))
            entry = d.get("entry", "")
            # 任务收尾也带上父节点：入口节点（`TaskTraining -> [TaskTraining]`）会显示成自派发，
            # 失败收尾就能看出"是谁结束了这个任务"。要赶在清 `active_task` 之前算。
            out.events.append(
                event_step(
                    ts,
                    f"任务结束 {entry} {'成功' if ret else '失败'}",
                    f"ret={me.group(2)}",
                    entry,
                    tid,
                    kind="task",
                    completed=ret,
                    px=line_px,
                )
            )
            if tid == active_task.get(line_px):
                active_task[line_px] = None
            out.task_ends.append((ts, entry, tid, ret, line_px))
            continue
        # 事件总线版任务收尾：有些 task 只有这条、没有 `task end:`（实测 PYTHON-2C 的
        # TaskMaintenance）。只用于判断"任务确实终止失败"，不额外造一条「任务结束」框。
        mtf = TASKER_TASK_RE.search(msg)
        if mtf:
            try:
                jf = json.loads(mtf.group(2))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                continue
            if mtf.group(1) == "Failed":
                tf_tid = jf.get("task_id")
                if isinstance(tf_tid, int) and (
                    target_px is None or line_px == target_px
                ):
                    task_failed.append((ts, tf_tid, line_px))
            continue

        # 识别结果（命中或不命中都记）
        mr = RECO_RE.search(msg)
        if mr:
            # `--pid` 必须在解析 reco 时就过滤：`reco` 行本身不带 task_id，不能留到后面再猜。
            if target_px is not None and line_px != target_px:
                continue
            try:
                j = json.loads(mr.group(1))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                stats.reco_truncated_skipped += 1
                continue
            rid = j.get("reco_id")
            if isinstance(rid, int):
                recl_by_id[(line_px, rid)] = j
            name = j.get("name", "")
            if INTERNAL_NAME_RE.match(name) and not keep_internal:
                stats.lines_internal_skipped += 1
                continue
            texts: list[str] = []
            collect_texts(j.get("detail"), texts)
            out.attempts.append(
                attach_parent(
                    Step(
                        ts=ts,
                        name=name,
                        completed=bool(j.get("box")),
                        reco_id=rid if isinstance(rid, int) else None,
                        algorithm=j.get("algorithm", ""),
                        box=j.get("box"),
                        texts=texts,
                        reco_detail=j.get("detail"),
                        kind="hit" if j.get("box") else "miss",
                    ),
                    line_px,
                )
            )
            continue

        # StopTask 成功后 run_next 可直接 need_to_stop，跳过 node done。
        # 只认带任务身份的动作成功事件；外部停止也会写 need_to_stop。
        stop = STOP_ACTION_RE.search(msg) if "StopTask" in msg else None
        if stop and (target_px is None or line_px == target_px):
            try:
                info = json.loads(stop.group(1))
            except json.JSONDecodeError:
                continue
            action_info = info.get("action_details")
            if (
                not isinstance(action_info, dict)
                or action_info.get("action") != "StopTask"
            ):
                continue
            tid = info.get("task_id")
            aid = info.get("action_id", action_info.get("action_id"))
            name = info.get("name") or action_info.get("name")
            if (
                not isinstance(tid, int)
                or not isinstance(aid, int)
                or not isinstance(name, str)
                or not name
                or (task_id is not None and tid != task_id)
                or (not keep_internal and INTERNAL_NAME_RE.match(name))
                or action_info.get("success") is False
            ):
                continue
            stop_key = (line_px, tid, aid)
            if stop_key not in stops:
                terminal = Step(
                    ts=ts,
                    name=name,
                    completed=True,
                    task_id=tid,
                    action="StopTask",
                    action_ok=True,
                    action_id=aid,
                    stack_depth=len(stack_frames.get((line_px, line_tx), [])),
                )
                stops[stop_key] = attach_parent(terminal, line_px)
            continue

        # 动作失败事件（Node.Action.Failed）：比框架随后补的 `node not completed` 早且精确
        mf = ACTION_FAILED_RE.search(msg)
        if mf:
            if target_px is not None and line_px != target_px:
                continue
            try:
                jf = json.loads(mf.group(1))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                continue
            node_name = jf.get("name") or ""
            ad = jf.get("action_details") or {}
            act_name = ad.get("action") or ""
            act_aid = ad.get("action_id")
            tid = jf.get("task_id")
            tid = tid if isinstance(tid, int) else None
            key = (node_name, tid, act_aid, act_name)
            prev = seen_action_failed.get(key)
            if (
                prev is not None
                and (ts - prev).total_seconds() <= ACTION_FAILED_DEDUP_SECONDS
            ):
                continue
            seen_action_failed[key] = ts
            # 动作没派发时 `action` 与 `action_details.name` 都是空串、`action_id` 是 0
            label = f"动作失败 {act_name}" if act_name else "动作未派发"
            out.events.append(
                event_step(
                    ts,
                    label,
                    node_name,
                    node_name,
                    task_ref=tid,
                    px=line_px,
                    task_id=tid,
                )
            )
            continue

        # 事件总线版识别终态：`!!!OnEventNotify!!!` 优先，`ctx_event_sink` 兜底。
        mo = RECO_EVENT_ON_RE.search(msg)
        if mo:
            if target_px is not None and line_px != target_px:
                continue
            try:
                details = json.loads(mo.group(2))
            except json.JSONDecodeError:
                continue
            step = event_reco_step(ts, mo.group(1), details, line_px)
            if step is not None:
                event_reco_on.append(step)
            continue
        mc = RECO_EVENT_CTX_RE.search(msg)
        if mc:
            if target_px is not None and line_px != target_px:
                continue
            try:
                details = json.loads(mc.group(2))
            except json.JSONDecodeError:
                continue
            step = event_reco_step(ts, mc.group(1), details, line_px)
            if step is not None:
                event_reco_ctx.append(step)
            continue

        # 动作结果
        ma = ACTION_RE.search(msg)
        if ma:
            try:
                j = json.loads(ma.group(1))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                continue
            aid = j.get("action_id")
            if isinstance(aid, int):
                act_by_id[(line_px, aid)] = j
            continue

        # 节点执行完毕（主流程的一步）
        md = NODE_DONE_RE.search(msg)
        if md:
            try:
                j = json.loads(md.group(1))
            except json.JSONDecodeError:
                stats.truncated_skipped += 1
                continue
            tid = int(md.group(2))
            name = j.get("name", "")
            if INTERNAL_NAME_RE.match(name) and not keep_internal:
                stats.lines_internal_skipped += 1
                continue
            if target_px is not None and line_px != target_px:
                # 别的进程的同号任务：task_id 在各进程内复用。其余任务的第一步仍可当
                # “本任务之后第一件别的事”来给没有 task end 的任务收右界（既有口径）。
                stats.lines_other_task += 1
                stats.other_task_ts.append(ts)
                continue
            if task_id is not None and tid != task_id:
                stats.lines_other_task += 1
                stats.other_task_ts.append(ts)
                continue
            if active_task.get(line_px) != tid:
                # 没有 task start 的日志（Sentry 导出）以 node done 的第一个 task 为界：
                # 换了 task 就把上一条链残留的 jumpback 栈清掉，别串到这一步。
                stack_frames.pop((line_px, line_tx), None)
                last_stack_step.pop((line_px, line_tx), None)
            active_task[line_px] = (
                tid  # 正在跑哪个 task：给框架级事件判父节点用（line_px 取自本行）
            )
            # 这份日志里可能一条 `task start` 都没有（实测 Sentry 拉回来的就没有），
            # 所以"正在跑哪个 task"以 node done 为准，给框架级事件判父节点用
            reco = recl_by_id.get((line_px, j.get("reco_id")), {})
            act = act_by_id.get((line_px, j.get("action_id")), {})
            texts: list[str] = []
            collect_texts(reco.get("detail"), texts)
            new_step = attach_parent(
                Step(
                    ts=ts,
                    name=name,
                    completed=bool(j.get("completed")),
                    reco_id=j.get("reco_id"),
                    action_id=j.get("action_id"),
                    node_id=j.get("node_id"),
                    task_id=tid,
                    algorithm=reco.get("algorithm", ""),
                    box=reco.get("box"),
                    texts=texts,
                    action=act.get("action", ""),
                    action_ok=act.get("success"),
                ),
                line_px,
            )
            new_step.stack_depth = len(stack_frames.get((line_px, line_tx), []))
            out.steps.append(new_step)
            last_stack_step[(line_px, line_tx)] = new_step
            continue

        # 节点级失败事件：**只记录，不立即出框**——可恢复的失败也会发，全画会刷屏。
        # 末尾按"任务确实终止"挑每个 task 的最后一条出框（见 parse_log 末尾）。
        if PIPE_FAILED_MARK_RE.search(msg):
            pf_name, pf_tid = "", None
            mj = PIPE_FAILED_DETAILS_RE.search(msg)
            if mj:
                try:
                    jpf = json.loads(mj.group(1))
                except json.JSONDecodeError:
                    jpf = {}
                pf_name = str(jpf.get("name") or "")
                raw_tid = jpf.get("task_id")
                pf_tid = raw_tid if isinstance(raw_tid, int) else None
            if not pf_name:
                mn = PIPE_FAILED_NAME_RE.search(msg)
                if mn:
                    pf_name = mn.group(1)
            if not pf_name:
                # 被导出行尾裁断（没有收尾 `}]`）：依次尝试取**顶层** `"name"`：
                # 1) `"focus":null,"name":"…"`；2) focus 是对象时 `},"name":"…"`；
                # 3) 实在没有才退回第一个 `"name"`（可能拿到 focus 自己的名字）。
                mrel = (
                    re.search(r'"focus":\s*null\s*,\s*"name":"([^"\\]+)"', msg)
                    or re.search(r'\},"name":"([^"\\]+)"', msg)
                    or PIPE_FAILED_NAME_FIELD_RE.search(msg)
                )
                if mrel:
                    pf_name = mrel.group(1)
            if pf_tid is None:
                mtid = PIPE_FAILED_TASK_FIELD_RE.search(msg)
                if mtid:
                    pf_tid = int(mtid.group(1))
            if pf_name:
                pipeline_failures.append((ts, pf_name, pf_tid, line_px))
            continue

        # 异常
        mt = TIMEOUT_RE.search(msg)
        if mt:
            if target_px is not None and line_px != target_px:
                continue
            dur, tout = mt.group("dur"), mt.group("tout")
            dur_ok = bool(dur and mt.group("dur_ms"))
            tout_ok = bool(tout and mt.group("tout_ms"))
            if dur_ok and tout_ok:
                detail = f"{dur}ms > timeout {tout}ms"
            else:
                # 导出按字节裁剪会把行尾的两个字段切掉一半（本机实测 1 条）。
                # 如实标注，不猜数字、也不把这条超时事件整条丢掉。
                stats.truncated_kept += 1
                seen = []
                if dur:
                    seen.append(
                        f"duration_since(start_clock)={dur}{'ms' if dur_ok else '(截断)'}"
                    )
                if tout:
                    seen.append(f"reco_timeout={tout}{'ms' if tout_ok else '(截断)'}")
                detail = "行尾被截断" + (
                    "，" + "  ".join(seen) if seen else "，两个数字都缺失"
                )
            out.events.append(
                event_step(
                    ts,
                    f"识别超时 {mt.group('name')}",
                    detail,
                    mt.group("name"),
                    px=line_px,
                )
            )
            continue
        mi = INVALID_RE.search(msg)
        if mi:
            if target_px is not None and line_px != target_px:
                continue
            out.events.append(
                event_step(ts, "invalid node id", mi.group(1), mi.group(1), px=line_px)
            )
            continue
        mn = NOT_COMPLETED_RE.search(msg)
        if mn:
            if target_px is not None and line_px != target_px:
                continue
            out.events.append(
                event_step(
                    ts, "node not completed", mn.group(1), mn.group(1), px=line_px
                )
            )
            continue

        # 上面全不匹配：可能是被导出裁断的记录
        _count_truncated(msg, stats, line_px, target_px)

    if task_id is not None or target_px is not None:
        if task_id is not None:
            # 严格过滤，不回退成"保留全部事件"：兜底会把别的任务的失败收尾画进单任务图里。
            # 框架级事件（task_id=None：Task timeout / invalid node id / node not completed）本身没法
            # 归属，改用**选中任务的活动区间**排掉别的运行——装了多次运行的日志里它们的 task_id 全是空，
            # 只按 task_id 过滤会漏。
            # 只记"本来会画进图里"的那些（进图的只有失败事件），否则正常窗口也会刷一条提示。
            out.span = task_span(out, task_id)
            if out.span is None:
                # 仅事件日志没有 node-done：用本任务 NextList 与带 task_id 的终止事件
                # 建立有界窗口，不能把后续其他任务的无归属错误纳入。
                starts = [
                    stat.first_ts
                    for (tid, _), stat in out.nextlist_stats.items()
                    if tid == task_id and stat.first_ts is not None
                ]
                ends = [
                    ts
                    for ts, tid, px in task_failed
                    if tid == task_id and (target_px is None or px == target_px)
                ]
                ends += [
                    ts
                    for ts, _entry, tid, _ret, px in out.task_ends
                    if tid == task_id and (out.target_px is None or px == out.target_px)
                ]
                if starts:
                    lo = min(starts)
                    valid_ends = [ts for ts in ends if ts >= lo]
                    if valid_ends:
                        out.span = (lo, min(valid_ends))
        kept: list[Step] = []
        dropped = 0
        for event in out.events:
            owned = (target_px is None or event.px == target_px) and (
                task_id is None or event.task_id in (None, task_id)
            )
            inside = (
                task_id is None
                or not out.span
                or event.task_id is not None
                or (out.span[0] <= event.ts <= out.span[1])
            )
            if owned and inside:
                kept.append(event)
            elif not event.completed and task_id is not None:
                dropped += 1
        stats.events_dropped = dropped
        out.events = kept

    # 事件总线的同一识别在 OnEventNotify / ctx_event_sink 各有一条：按 (Px, reco_id) 去重，
    # OnEventNotify 先入表，保留它更完整的字段；没有 reco_id 的退化成 (Px, name, ts)。
    event_merged: list[Step] = []
    event_seen: set[tuple] = set()
    for step in [*event_reco_on, *event_reco_ctx]:
        key = (
            (step.px, step.reco_id)
            if step.reco_id is not None
            else (step.px, step.name, step.ts)
        )
        if key in event_seen:
            continue
        event_seen.add(key)
        event_merged.append(step)
    event_merged.sort(key=lambda step: step.ts)
    out.reco_event_attempts = event_merged

    # 不让补画的一步阻断仅事件模式。反转前的原始 reco 可能是 miss，
    # 用同一任务最后一次识别终态关联，不能按名字回找较早轮次的成功记录。
    done = {(s.px, s.task_id, s.action_id) for s in out.steps} if stops else set()
    for stop_key, terminal in stops.items():
        if stop_key in done:
            continue
        hit = next(
            (
                s
                for s in reversed(event_merged)
                if s.px == terminal.px
                and s.task_id == terminal.task_id
                and s.ts <= terminal.ts
            ),
            None,
        )
        if hit and hit.completed and hit.name == terminal.name:
            terminal.reco_id = hit.reco_id
            terminal.algorithm = hit.algorithm
            terminal.box = hit.box
            terminal.texts = hit.texts
            if hit.reco_id is not None:
                for attempt in reversed(out.attempts):
                    if attempt.px == hit.px and attempt.reco_id == hit.reco_id:
                        attempt.completed, attempt.kind, attempt.box = (
                            True,
                            "hit",
                            hit.box,
                        )
                        break

    # `--task-id` 时识别记录没有自带归属，先在正常/仅事件任务判定窗口可用时记下；
    # `_synthesize_steps()` 如果自己又夹了更窄的窗口，会覆盖成实际过滤用的那一段。
    if task_id is not None and out.span is not None:
        # 任务入口的 reco 可能早于第一条 node done（task start 在两者之间）：
        # `task_span()` 的左界只到 node done，不能直接当识别记录窗口。task start 事件带
        # task_id 与 px（`event_step` 已补 px），取同 task 最早一条做左界即可；右界不动。
        starts = [
            event.ts
            for event in out.events
            if event.task_id == task_id
            and event.name.startswith("任务开始")
            and (target_px is None or event.px == target_px)
        ]
        left = min([out.span[0], *starts])
        out.attempt_span = (left, out.span[1])
    else:
        out.attempt_span = None
    _drop_sub_recognition_attempts(out, task_id)
    _synthesize_steps(out, task_id)
    for stop_key, terminal in stops.items():
        if stop_key in done:
            continue
        if out.derived_from == "attempts" and terminal.reco_id is not None:
            out.steps = [
                s
                for s in out.steps
                if (s.px, s.reco_id) != (terminal.px, terminal.reco_id)
            ]
        out.steps.append(terminal)
    if stops:
        out.steps.sort(key=lambda s: s.ts)
    # 父节点覆盖率的账按**最终进图的步骤**算（过滤与合成都已结束）
    for step in out.steps:
        if step.parent_source == "nextlist":
            stats.parent_resolved += 1
        elif step.parent_source == "walk":
            stats.parent_fallback_walk += 1
        elif step.parent_source == "entry":
            stats.parent_fallback_entry += 1
        elif step.parent_source == "chain":
            stats.parent_derived += 1
        else:
            stats.parent_unknown += 1
    # 终止失败框：只在「任务确实终止失败」时，取该 task 最后一条
    # `Node.PipelineNode.Failed` 出框。可恢复的节点失败（占绝大多数）不出框，避免满屏红。
    if task_failed and pipeline_failures:
        seen_terminal: set[tuple[str, str, datetime]] = set()
        for tf_ts, tf_tid, tf_px in task_failed:
            if target_px is not None and tf_px != target_px:
                continue
            if task_id is not None and tf_tid != task_id:
                continue
            cands: list[tuple[datetime, str, int | None, str]] = [
                pf
                for pf in pipeline_failures
                if pf[2] == tf_tid
                and pf[3] == tf_px
                and pf[0] <= tf_ts
                and (tf_ts - pf[0]).total_seconds() <= 30.0
            ]
            if not cands:
                continue
            best = max(cands, key=lambda p: p[0])
            key = (best[3], best[1], best[0])
            if key in seen_terminal:
                continue
            seen_terminal.add(key)
            # 同节点、同秒已经有失败事件（超时 / invalid / not completed / 动作失败）就不重复
            if any(
                e.name.endswith(best[1])
                and abs((e.ts - best[0]).total_seconds()) <= 2.0
                for e in out.events
            ):
                continue
            # 只检查本次终止前最后一段派发记录，不拿整任务历史累计 miss 推断原因。
            recent = sorted(
                (
                    d
                    for d in nextlists
                    if d.task_id == best[2] and d.px == best[3] and d.ts <= best[0]
                ),
                key=lambda d: d.ts,
            )
            misses: list[Dispatcher] = []
            for dispatch in reversed(recent):
                if dispatch.name != best[1] or dispatch.kind == "succeeded":
                    break
                if dispatch.kind == "failed":
                    if misses and dispatch.candidates != misses[0].candidates:
                        break
                    misses.append(dispatch)
            suspected_timeout = (
                len(misses) >= 2
                and (best[0] - misses[0].ts).total_seconds() <= 3.0
                and (misses[0].ts - misses[-1].ts).total_seconds() >= 1.0
            )
            label = "疑似识别超时" if suspected_timeout else "节点失败（原因未知）"
            reason = (
                f"候选全未命中 ×{len(misses)}，持续 {(misses[0].ts - misses[-1].ts).total_seconds():.1f}s；缺少明确超时日志"
                if suspected_timeout
                else "仅有 PipelineNode.Failed；缺少具体失败原因"
            )
            out.events.append(
                event_step(
                    best[0],
                    f"{label} {best[1]}",
                    reason,
                    best[1],
                    best[2],
                    px=best[3],
                    task_id=best[2],
                )
            )
        out.events.sort(key=lambda s: s.ts)

    _mark_agent_missing(out)
    if cache_key is not None and len(out.attempts) <= _PARSE_CACHE_MAX_STEPS:
        _PARSE_CACHE[cache_key] = out
        while len(_PARSE_CACHE) > _PARSE_CACHE_MAX:
            _PARSE_CACHE.pop(next(iter(_PARSE_CACHE)))
    return out


@dataclass
class TaskRef:
    """日志里的一个任务实例。

    `task_id` 在每个进程里从同一个基数重新分配（本机实测 200000001 在 Px15316 与 Px6448
    各出现一次）；同一进程重启后也会复用编号，所以 `(px, task_id)` 还可能是多个实例。
    `instance` 是同一键内按出现顺序的 1 起始序号，画图时再用 `first_ts`/`to` 时间窗隔离。

    `ret` / `failure_ts` / `failure` 只供“挑最近一次失败”这类选择用，不参与画图：
    `ret=false` 来自 `task end:`，`Tasker.Task.Failed` 是部分任务没有 task end 时的补充；
    两者都没有的任务（日志被截断、进程被杀）保持 `ret=None`，由调用方按现场图兜底。
    """

    px: str
    task_id: int
    entry: str = ""
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    steps: int = 0
    end_ts: datetime | None = None
    ret: bool | None = None
    failure_ts: datetime | None = None
    failure: str = ""
    instance: int = 0
    # `first_ts` 是窗口内最早可见的事件（可能被 --from 切到 node done），`_started` 只记
    # 真正的开始事件，用来识别旧式与事件总线在同一时刻写的两条开始记录。
    _started: datetime | None = field(default=None, repr=False, compare=False)
    _legacy_steps: int = field(default=0, repr=False, compare=False)
    _event_steps: int = field(default=0, repr=False, compare=False)

    def label(self) -> str:
        return f"{self.px}/{self.task_id}"

    def window(self) -> str:
        lo = _fmt_ts(self.first_ts)
        hi = _fmt_ts(self.last_ts)
        return f"{lo} ~ {hi}"


def scan_tasks(
    log, t_from: datetime | None = None, t_to: datetime | None = None
) -> list[TaskRef]:
    """列出日志里所有任务实例，按开始时间排序。

    同时识别旧式 `task start:` / `PipelineTask node done` / `task end:` 与事件总线
    `Tasker.Task.Starting|Succeeded|Failed` / `Node.PipelineNode.Succeeded|Failed`。
    节点终态两种通道都有时只取旧式计数，不能相加。每次开始建一个新实例；旧式与事件总线
    在同一时刻写的重复开始/结束按 1 秒内合并。只保留真有节点执行记录的实例。
    时间窗只裁剪记录，窗口外的 task start 仍用于回填入口名。
    """
    instances: dict[tuple[str, int], list[TaskRef]] = {}
    # 任务入口与窗口无关：`--from` 会切掉任务开始行，但入口名仍是这个任务的静态属性。
    # 先全量记住（带时间），最后按实例开始前最近的一条补回——同号跨实例时不会串用入口名。
    entry_marks: dict[tuple[str, int], list[tuple[datetime, str]]] = {}
    stats = ParseStats()

    def remember_entry(px: str, tid: int, ts: datetime, entry: str) -> None:
        if entry:
            entry_marks.setdefault((px, tid), []).append((ts, entry))

    def new_ref(px: str, tid: int, ts: datetime, entry: str = "") -> TaskRef:
        items = instances.setdefault((px, tid), [])
        ref = TaskRef(
            px=px,
            task_id=tid,
            entry=entry,
            first_ts=ts,
            last_ts=ts,
            instance=len(items) + 1,
        )
        items.append(ref)
        return ref

    def touch(ref: TaskRef, ts: datetime) -> None:
        if ref.first_ts is None or ts < ref.first_ts:
            ref.first_ts = ts
        if ref.last_ts is None or ts > ref.last_ts:
            ref.last_ts = ts

    def open_ref(px: str, tid: int, ts: datetime) -> TaskRef:
        items = instances.get((px, tid), [])
        ref = next(
            (
                item
                for item in reversed(items)
                if item.end_ts is None and item.failure_ts is None
            ),
            None,
        )
        if ref is None and items:
            ref = items[-1]
        if ref is None:
            ref = new_ref(px, tid, ts)
        return ref

    def add_start(px: str, tid: int, ts: datetime, entry: str) -> None:
        items = instances.setdefault((px, tid), [])
        previous = items[-1] if items else None
        if (
            previous is not None
            and previous.end_ts is None
            and previous.failure_ts is None
            and previous._started is not None
            and abs((ts - previous._started).total_seconds()) <= 1.0
        ):
            # 同一次开始的旧式行与事件总线行只算一个实例。
            if not previous.entry and entry:
                previous.entry = entry
            touch(previous, ts)
            return
        ref = new_ref(px, tid, ts, entry)
        ref._started = ts

    def add_end(
        px: str,
        tid: int,
        ts: datetime,
        entry: str,
        ret: bool | None,
        *,
        tasker_failed: bool = False,
        legacy: bool = False,
    ) -> None:
        items = instances.setdefault((px, tid), [])
        latest = items[-1] if items else None
        duplicate = (
            latest
            if latest is not None
            and latest.end_ts is not None
            and abs((latest.end_ts - ts).total_seconds()) <= 1.0
            else None
        )
        if duplicate is not None:
            # 同一次结束的两个通道；旧式带 ret，优先用它，事件总线只补失败信息。
            if ret is not None:
                duplicate.ret = ret
            if legacy and ret is False and not duplicate.failure:
                duplicate.failure_ts = ts
                duplicate.failure = "任务结束失败"
            if tasker_failed and not duplicate.failure:
                duplicate.failure_ts = ts
                duplicate.failure = "Tasker 报告失败"
            if not duplicate.entry and entry:
                duplicate.entry = entry
            touch(duplicate, ts)
            return
        ref = next(
            (
                item
                for item in reversed(items)
                if item.end_ts is None and item.failure_ts is None
            ),
            None,
        )
        if ref is None:
            ref = new_ref(px, tid, ts, entry)
        if not ref.entry and entry:
            ref.entry = entry
        ref.end_ts = ts
        if ret is not None:
            ref.ret = ret
        if legacy and ret is False:
            ref.failure_ts = ts
            ref.failure = "任务结束失败"
        if tasker_failed and not ref.failure:
            ref.failure_ts = ts
            ref.failure = "Tasker 报告失败"
        touch(ref, ts)

    def add_step(px: str, tid: int, ts: datetime, *, legacy: bool) -> None:
        ref = open_ref(px, tid, ts)
        if legacy:
            ref._legacy_steps += 1
        else:
            ref._event_steps += 1
        touch(ref, ts)

    for raw in _read_lines(log, stats):
        m = LINE_RE.match(raw.rstrip("\n"))
        if not m:
            continue
        ts = parse_ts(m.group("ts"))
        px = m.group("px")
        msg = m.group("msg")
        in_window = not ((t_from and ts < t_from) or (t_to and ts > t_to))
        md = NODE_DONE_RE.search(msg)
        if md:
            tid = int(md.group(2))
            if in_window:
                add_step(px, tid, ts, legacy=True)
            continue
        mne = NODE_EVENT_RE.search(msg)
        if mne:
            try:
                d = json.loads(mne.group("details"))
            except json.JSONDecodeError:
                continue
            tid = d.get("task_id")
            if not isinstance(tid, int):
                continue
            if in_window:
                add_step(px, tid, ts, legacy=False)
            continue
        ms = TASK_START_RE.search(msg)
        if ms:
            try:
                d = json.loads(ms.group(1))
            except json.JSONDecodeError:
                continue
            tid = int(d.get("task_id", 0))
            entry = d.get("entry", "")
            remember_entry(px, tid, ts, entry)
            if in_window:
                add_start(px, tid, ts, entry)
            continue
        me = TASK_END_RE.search(msg)
        if me:
            try:
                d = json.loads(me.group(1))
            except json.JSONDecodeError:
                continue
            tid = int(d.get("task_id", 0))
            entry = d.get("entry", "")
            remember_entry(px, tid, ts, entry)
            if in_window:
                add_end(
                    px,
                    tid,
                    ts,
                    entry,
                    me.group(2) == "true",
                    legacy=True,
                )
            continue
        mtf = TASKER_TASK_RE.search(msg)
        if mtf:
            try:
                d = json.loads(mtf.group("details"))
            except json.JSONDecodeError:
                continue
            tid = d.get("task_id")
            if not isinstance(tid, int):
                continue
            entry = d.get("entry", "")
            remember_entry(px, tid, ts, entry)
            if not in_window:
                continue
            kind = mtf.group("kind")
            if kind == "Starting":
                add_start(px, tid, ts, entry)
            elif kind == "Succeeded":
                add_end(px, tid, ts, entry, True)
            else:
                add_end(px, tid, ts, entry, None, tasker_failed=True)
            continue
    refs = [ref for items in instances.values() for ref in items]
    for ref in refs:
        if not ref.entry:
            marks = sorted(entry_marks.get((ref.px, ref.task_id), []))
            cutoff = ref.first_ts or datetime.max
            earlier = [entry for ts, entry in marks if ts <= cutoff]
            ref.entry = earlier[-1] if earlier else (marks[-1][1] if marks else "")
        # 同一实例的双通道节点终态只取一个来源：有旧式 node done 就只用旧式。
        ref.steps = ref._legacy_steps or ref._event_steps
    # 只留真有节点执行的：`MaaTaskerPostStop` 那种停止指令只有 task start、0 步，
    # 画不出图，列在表里只是噪音（本机实测 6 条）。
    return sorted(
        (r for r in refs if r.steps),
        key=lambda r: (r.first_ts or datetime.min, r.px, r.task_id, r.instance),
    )
