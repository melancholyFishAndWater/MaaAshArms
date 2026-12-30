"""常用绘制方案：本地 `latest`（最近一次运行 / 最新失败 / 最近一次任务链）。

历史会话里反复出现的“绘制本地最近一次每日赠礼”“绘制最新失败”“绘制最新任务链”都要先
人工 `--list-tasks` 找 `(px, task_id)`，再拼 `cases --case --task-id --pid --from --to`。
这里把这一步做成命令：扫描本地 debug 日志（当前 + 轮转，默认检查已知安装根），按任务名
（界面 label / 名称 / 入口都认）和失败状态选出要画的任务，再走 `cases.runner.run_case`。

方案与现有能力的分工：

- `latest --failed`：本地最新一次失败（`task end ret=false`，日志没有收尾时看现场图）；
- `latest --task 每日赠礼`：某个任务最近一次运行；
- `latest --run`：最近一次启动（同一 `Px`）的整条任务链；
- `latest --task 每日赠礼 --all`：窗口内该任务的每次运行各画一张。

按版本批量重绘、单问题取证、本地全部任务仍走 `cases` / `sentry evidence` 的既有参数，
本模块只补“从本地日志里挑最近一次”这一层。
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from tools._logging import configure_tool_logging
from tools.drawing.lib.flow_from_log import DEFAULT_OUTDIR, FlowOptions, scan_tasks

from .cases import release_mark
from .cases.local_release import LOCAL_LOG_RE, default_root
from .cases.output import artifact_files, load_manifest, save_manifest
from .cases.pack import load_case
from .cases.runner import run_case
from .flowlog.media import export_scene_images
from .flowlog.logparse import TaskRef
from .flowlog.paths import (
    REPO_ROOT,
    reconcile_outdir,
    should_reconcile_default_outdir,
)

log = logging.getLogger("tools.drawing.latest")

# 任务最后一步之后多久内的现场图仍然算这次任务的失败现场（与 cases.scene.MATCH_SECONDS 同量级）。
MATCH_SECONDS = 900
# 任务开始前多久内的现场图还算这次任务（任务入口动作失败时，现场图可能比第一个 node done 早）。
ON_ERROR_LEAD_SECONDS = 60

_ON_ERROR_NAME_RE = re.compile(
    r"^(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})\.(\d{2})\.(\d{3})_"
)


@dataclass(frozen=True)
class Candidate:
    """一个可选中的本地任务运行。"""

    log_path: str
    task: TaskRef
    failed_at: datetime | None = None
    failure: str = ""
    window_end: datetime | None = None

    @property
    def is_failed(self) -> bool:
        return self.failed_at is not None


@dataclass(frozen=True)
class _InterfaceTask:
    entry: str
    aliases: tuple[str, ...]


@lru_cache(maxsize=1)
def _interface_tasks() -> tuple[_InterfaceTask, ...]:
    """`assets/interface.json` 的任务表：`entry` 与面板 label / 名称的对照。

    读不到就返回空表，退化成只按 `entry` 做子串匹配——不阻断绘图。
    """
    path = Path(REPO_ROOT) / "assets" / "interface.json"
    try:
        raw = path.read_text(encoding="utf-8")
        from tools._pipeline_state import strip_jsonc

        data = json.loads(strip_jsonc(raw))
    except (OSError, ValueError, ImportError):
        return ()
    rows: list[_InterfaceTask] = []
    for task in data.get("task") or []:
        if not isinstance(task, dict):
            continue
        entry = str(task.get("entry") or "").strip()
        if not entry:
            continue
        aliases = tuple(
            str(task.get(key) or "").strip()
            for key in ("name", "label")
            if str(task.get(key) or "").strip()
        )
        rows.append(_InterfaceTask(entry=entry, aliases=aliases))
    return tuple(rows)


def task_matches(task: TaskRef, query: str) -> bool:
    """任务是否匹配查询：界面 label、`name`、`entry` 都认，大小写不敏感。

    支持子串，因为面板文字常带括号说明（`自动活动（只能单独启动）`），用户通常只说
    `自动活动`。`entry` 去掉 `Task` 前缀后也参与匹配（`Gift` ↔ `TaskGift`）。
    """
    needle = query.strip().casefold()
    if not needle:
        return True
    entry = str(getattr(task, "entry", "") or "")
    folded_entry = entry.casefold()
    if needle in folded_entry:
        return True
    short_entry = folded_entry[4:] if folded_entry.startswith("task") else folded_entry
    if needle in short_entry or (short_entry and short_entry in needle):
        return True
    for row in _interface_tasks():
        if row.entry.casefold() != folded_entry:
            continue
        for alias in row.aliases:
            folded = alias.casefold()
            if needle == folded or needle in folded or folded in needle:
                return True
        break
    return False


def _logs_in_dir(directory: str) -> list[str]:
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    return [
        os.path.join(directory, name)
        for name in names
        if LOCAL_LOG_RE.match(name) and os.path.isfile(os.path.join(directory, name))
    ]


def _looks_like_debug_dir(path: Path) -> bool:
    """目录下直接有框架日志（`maafw*.log` / `maa*.log`）。"""
    return bool(_logs_in_dir(str(path)))


def _default_roots() -> list[Path]:
    """默认检查的本地安装根：用户口述过的目录，外加本机安装的常见位置。"""
    roots: list[Path] = [Path(REPO_ROOT) / "debug"]
    env = os.environ.get("MAA_DRAWING_LOCAL_ROOT")
    if env:
        roots.append(Path(env) / "debug")
    roots.append(Path(default_root()) / "debug")
    for text in glob.glob("D:/MaaAshArms*/debug"):
        roots.append(Path(text))
    auto = Path("D:/AUTO-MAS/data/mfw")
    if auto.is_dir():
        roots.extend(
            child / "debug"
            for child in sorted(auto.iterdir())
            if (child / "debug").is_dir()
        )
    roots.append(Path("D:/Downloads/debug"))
    return roots


def discover_logs(paths: list[str] | None = None, days: int = 14) -> list[str]:
    """把用户给的路径展开成本地框架日志列表。

    `PATH` 可以是安装根（含 `debug/`）、`debug/` 目录本身、单份日志，或 AUTO-MAS 那种
    “实例目录/实例目录/…”的父目录。没给路径时用 `_default_roots()`；`days>0` 只留 mtime
    在窗口内的日志（真正按任务时间过滤在 `collect_candidates()` 里再做一次）。
    """
    found: list[str] = []
    for raw in paths or [str(path) for path in _default_roots()]:
        path = Path(raw).expanduser()
        if not path.exists():
            continue
        if path.is_file():
            if LOCAL_LOG_RE.match(path.name):
                found.append(str(path.resolve()))
            continue
        if not path.is_dir():
            continue
        if _looks_like_debug_dir(path):
            found.extend(_logs_in_dir(str(path)))
            continue
        debug = path / "debug"
        if debug.is_dir():
            found.extend(_logs_in_dir(str(debug)))
            continue
        for child in sorted(path.iterdir()):
            if child.is_dir() and (child / "debug").is_dir():
                found.extend(_logs_in_dir(str(child / "debug")))
    unique: dict[str, str] = {}
    for path_text in found:
        try:
            resolved = str(Path(path_text).resolve())
            unique.setdefault(os.path.normcase(resolved), resolved)
        except OSError:
            continue
    kept: list[str] = []
    cutoff = (
        datetime.now().timestamp() - days * 86400 if days > 0 else None
    )
    for path_text in unique.values():
        if cutoff is not None:
            try:
                if os.path.getmtime(path_text) < cutoff:
                    continue
            except OSError:
                continue
        kept.append(path_text)
    return sorted(kept, key=lambda text: os.path.getmtime(text), reverse=True)


def _on_error_times(debug_dir: str) -> list[datetime]:
    """debug 目录 `on_error/` 下所有现场图的抓图时刻（文件名前缀）。"""
    times: list[datetime] = []
    root = os.path.join(debug_dir, "on_error")
    if not os.path.isdir(root):
        return times
    for current, _dirs, files in os.walk(root):
        for name in files:
            match = _ON_ERROR_NAME_RE.match(name)
            if not match:
                continue
            parts = [int(value) for value in match.groups()]
            try:
                times.append(
                    datetime(
                        parts[0],
                        parts[1],
                        parts[2],
                        parts[3],
                        parts[4],
                        parts[5],
                        parts[6] * 1000,
                    )
                )
            except ValueError:
                continue
    return sorted(times)


def _failure_from_on_error(
    task: TaskRef,
    times: list[datetime],
    window_end: datetime | None = None,
) -> datetime | None:
    """任务没有 `task end` 时，用任务窗口内的现场图判断它是否失败。

    `window_end` 是下一任务开始或本任务末步 + `MATCH_SECONDS` 的较小值；现场图
    落在它之后就不能算本任务，否则前一个未收尾任务会抢走后一个任务的失败现场。
    """
    first = getattr(task, "first_ts", None)
    if first is None or not times:
        return None
    last = getattr(task, "last_ts", None) or first
    lower = first - timedelta(seconds=ON_ERROR_LEAD_SECONDS)
    upper = last + timedelta(seconds=MATCH_SECONDS)
    if window_end is not None:
        upper = min(upper, window_end)
    hits = [stamp for stamp in times if lower <= stamp <= upper]
    return max(hits) if hits else None


def collect_candidates(
    log_paths: list[str],
    task_query: str = "",
    *,
    days: int = 14,
    now: datetime | None = None,
) -> list[Candidate]:
    """扫描这些日志，返回满足任务名过滤的本地任务运行（按开始时间从旧到新）。

    `days=0` 表示不限时间；任务时间用 `TaskRef.first_ts`，不用日志 mtime：轮转日志的
    文件名是轮转时刻，不是内容区间。
    """
    now = now or datetime.now()
    cutoff = now - timedelta(days=days) if days > 0 else None
    candidates: list[Candidate] = []
    for log_path in log_paths:
        try:
            tasks = scan_tasks(log_path)
        except (OSError, TypeError, ValueError) as exc:
            log.warning("跳过读不了的日志 %s：%s", log_path, exc)
            continue
        debug_dir = os.path.dirname(os.path.abspath(log_path))
        on_errors: list[datetime] | None = None
        same_px = sorted(
            (item for item in tasks if item.first_ts is not None),
            key=lambda item: item.first_ts,
        )
        for task in tasks:
            first = getattr(task, "first_ts", None)
            if cutoff is not None and (first is None or first < cutoff):
                continue
            if task_query and not task_matches(task, task_query):
                continue
            stamps = [
                stamp
                for stamp in (
                    getattr(task, "last_ts", None),
                    getattr(task, "end_ts", None),
                )
                if stamp is not None
            ]
            own_end = max(stamps) if stamps else None
            later = [
                item.first_ts
                for item in same_px
                if item.px == task.px
                and first is not None
                and item.first_ts is not None
                and item.first_ts > first
            ]
            ends = []
            if later:
                ends.append(min(later))
            if own_end is not None:
                ends.append(own_end + timedelta(seconds=MATCH_SECONDS))
            window_end = min(ends) if ends else None
            failed_at: datetime | None = None
            failure = ""
            if getattr(task, "failure_ts", None) is not None:
                failed_at = task.failure_ts
                failure = str(getattr(task, "failure", "") or "任务失败")
            elif getattr(task, "ret", None) is None:
                if on_errors is None:
                    on_errors = _on_error_times(debug_dir)
                failed_at = _failure_from_on_error(task, on_errors, window_end)
                if failed_at is not None:
                    failure = "有现场图（日志没有任务收尾）"
            elif task.ret is False:
                failed_at = getattr(task, "end_ts", None) or getattr(task, "last_ts", None)
                failure = str(getattr(task, "failure", "") or "任务结束失败")
            candidates.append(
                Candidate(
                    log_path=os.path.abspath(log_path),
                    task=task,
                    failed_at=failed_at,
                    failure=failure,
                    window_end=window_end,
                )
            )
    return sorted(
        candidates,
        key=lambda item: (
            getattr(item.task, "first_ts", None) or datetime.min,
            getattr(item.task, "px", ""),
            getattr(item.task, "task_id", 0),
            getattr(item.task, "instance", 0),
        ),
    )


def pick_candidates(
    candidates: list[Candidate],
    *,
    failed: bool = False,
    run: bool = False,
) -> list[Candidate]:
    """从候选里选出要画的任务。

    - 默认：最近一次任务（按 `first_ts`）；
    - `failed=True`：最近一次失败任务；
    - `run=True`：先选出基准任务，再返回同一份日志、同一 `Px` 的全部任务
      （`failed=True` 只决定基准任务取“最近一次失败”，不再筛掉同链的成功任务）。
    """
    pool = [item for item in candidates if item.is_failed] if failed else list(candidates)
    if not pool:
        return []
    base = max(
        pool,
        key=lambda item: (
            (item.failed_at or getattr(item.task, "first_ts", None) or datetime.min)
            if failed
            else (getattr(item.task, "first_ts", None) or datetime.min)
        ),
    )
    if not run:
        return [base]
    same_run = [
        item
        for item in candidates
        if item.log_path == base.log_path
        and getattr(item.task, "px", "") == getattr(base.task, "px", "")
    ]
    return sorted(
        same_run,
        key=lambda item: (
            getattr(item.task, "first_ts", None) or datetime.min,
            getattr(item.task, "instance", 0),
        ),
    )


def _fmt(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else "?"


def _print_candidates(candidates: list[Candidate]) -> None:
    head = (
        f"{'时间':<20} {'进程':<9} {'task_id':>9} {'实例':>4}  "
        f"{'入口':<16} 状态 / 日志"
    )
    print(head)
    print("-" * len(head))
    for item in candidates:
        task = item.task
        if item.is_failed:
            state = f"失败（{item.failure}）"
        elif getattr(task, "ret", None) is True:
            state = "成功"
        else:
            state = "无任务收尾"
        print(
            f"{_fmt(getattr(task, 'first_ts', None)):<20} "
            f"{getattr(task, 'px', ''):<9} {getattr(task, 'task_id', 0):>9} "
            f"{getattr(task, 'instance', 0):>4}  "
            f"{str(getattr(task, 'entry', '') or '-'):<16} {state}  {item.log_path}"
        )


def _draw_one(
    candidate: Candidate,
    args: argparse.Namespace,
    manifest: dict,
    kept: set[str],
    kept_images: set[str],
) -> bool:
    """画一个候选；成功/跳过返回 True，并把保留的产物名、现场图名收进集合。"""
    task = candidate.task
    first = getattr(task, "first_ts", None)
    options = FlowOptions(
        t_from=first,
        t_to=candidate.window_end,
        task_id=getattr(task, "task_id", None),
        px=getattr(task, "px", None),
        ui_task=str(getattr(task, "entry", "") or ""),
        thumbs=not args.no_thumbs,
    )
    case = load_case([candidate.log_path])
    try:
        result = run_case(
            case,
            options,
            outdir=args.outdir,
            mermaid=args.mermaid,
            force=args.force,
            manifest=manifest,
            origin="case",
            kept=kept,
        )
    except (FileNotFoundError, ValueError, OSError, ModuleNotFoundError) as exc:
        log.error("绘制失败：%s（%s）", candidate.log_path, exc)
        return False
    if result is not None:
        image_dir = os.path.dirname(os.path.abspath(result.path))
        image_stem = os.path.splitext(os.path.basename(result.path))[0]
        try:
            names = export_scene_images(image_dir, image_stem, result.scene_images)
        except (OSError, ValueError) as exc:
            log.warning("提示：现场图复制失败（%s）：%s", exc, image_dir)
        else:
            if names:
                log.info("现场图：%d 张 → %s", len(names), os.path.join(image_dir, "images"))
                kept_images.update(names)
    return True


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description="本地最近一次绘制方案：最新失败 / 指定任务最近一次 / 最近一次任务链。",
    )
    ap.add_argument(
        "paths",
        nargs="*",
        help="安装根（含 debug/）、debug 目录或单份 maafw*.log；可给多个。"
        "不给时检查工作区 debug/、D:/MaaAshArms*/debug、"
        "D:/AUTO-MAS/data/mfw/*/debug、D:/Downloads/debug 与 MAA_DRAWING_LOCAL_ROOT",
    )
    ap.add_argument(
        "--task",
        default="",
        help="任务名：界面 label（每日赠礼）、name（Gift）或 entry（TaskGift）都认",
    )
    ap.add_argument(
        "--failed",
        action="store_true",
        help="只选失败任务（task end ret=false；日志没有任务收尾时用任务窗口内的现场图判断）",
    )
    ap.add_argument(
        "--run",
        action="store_true",
        help="画基准任务所在的那次启动（同一 Px）的全部任务；与 --failed 一起用时"
        "以最近一次失败为基准，仍画整条链（含成功任务）",
    )
    ap.add_argument(
        "--all",
        dest="all_runs",
        action="store_true",
        help="把窗口内匹配到的每一次运行都各画一张（默认只画最近一次）",
    )
    ap.add_argument(
        "--days",
        type=int,
        default=14,
        help="只看最近 N 天内开始的任务（默认 14；0 = 不限）",
    )
    ap.add_argument(
        "--outdir",
        default=DEFAULT_OUTDIR,
        help=f"输出目录（默认 {DEFAULT_OUTDIR}；使用默认目录时画完后按本轮对账清理无关文件，"
        "保留本轮产物、输入与对应现场图；指向别处不清空）",
    )
    ap.add_argument("--list", action="store_true", help="只列出选中的任务，不画图")
    ap.add_argument(
        "--no-telemetry",
        action="store_true",
        help="兼容旧命令写法；latest 默认就是纯离线，没有遥测可关",
    )
    ap.add_argument("--no-thumbs", action="store_true", help="不贴截图")
    ap.add_argument("--force", action="store_true", help="忽略 manifest，强制重画")
    ap.add_argument("--mermaid", action="store_true", help="额外输出 .mmd")
    ap.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别（默认 INFO）",
    )
    ap.add_argument(
        "--log-file",
        default=None,
        help="日志文件路径（默认 temp/logs/drawing_latest_<时间戳>_<pid>.log；none = 只走控制台）",
    )
    return ap


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    parser = create_argument_parser(prog)
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments)
    if args.days < 0:
        parser.error("--days 不能小于 0")
    if args.run and args.all_runs:
        parser.error("--run 与 --all 互斥：整条任务链已经包含多次任务，不能同时要求每次运行各画一张")
    configure_tool_logging("drawing_latest", log_file=args.log_file, level=args.log_level)
    log_paths = discover_logs(args.paths or None, days=args.days)
    if not log_paths:
        log.error(
            "没找到本地框架日志（maafw*.log）。给一个安装根、debug/ 目录或单份日志，"
            "或用 MAA_DRAWING_LOCAL_ROOT 指定安装根。"
        )
        return 1
    candidates = collect_candidates(log_paths, "", days=args.days)
    matching = (
        [item for item in candidates if task_matches(item.task, args.task)]
        if args.task
        else list(candidates)
    )
    if not matching:
        suffix = f"（--task {args.task}）" if args.task else ""
        log.error("没有匹配的本地任务%s；先用 --list 看扫描到的日志与任务", suffix)
        return 1
    if args.all_runs:
        selected = (
            [item for item in matching if item.is_failed]
            if args.failed
            else list(matching)
        )
    elif args.run:
        base = pick_candidates(matching, failed=args.failed)
        if not base:
            log.error("没有匹配的任务%s", f"（--task {args.task}）" if args.task else "")
            return 1
        anchor = base[0]
        selected = [
            item
            for item in candidates
            if item.log_path == anchor.log_path
            and getattr(item.task, "px", "") == getattr(anchor.task, "px", "")
        ]
    else:
        selected = pick_candidates(matching, failed=args.failed)
    if not selected:
        log.error("没有匹配的任务%s", f"（--task {args.task}）" if args.task else "")
        return 1
    if args.list:
        _print_candidates(selected)
        return 0
    os.makedirs(args.outdir, exist_ok=True)
    manifest = load_manifest(args.outdir)
    release_mark.set_enabled(True)
    ok = 0
    kept: set[str] = set()
    kept_images: set[str] = set()
    for candidate in selected:
        if _draw_one(candidate, args, manifest, kept, kept_images):
            ok += 1
            save_manifest(args.outdir, manifest)
    if ok < len(selected):
        # 有失败就不对账：失败任务那张旧图可能是唯一还能看的，整目录清理会把它删掉。
        log.info(
            "提示：本轮有 %d/%d 个任务绘制失败，跳过默认目录清理（保留旧产物）",
            len(selected) - ok,
            len(selected),
        )
        return 1
    if should_reconcile_default_outdir(args.outdir):
        keep_paths: list[str | None] = [
            *(args.paths or []),
            *(candidate.log_path for candidate in selected),
            args.log_file,
        ]
        for candidate in selected:
            base = os.path.dirname(os.path.abspath(candidate.log_path))
            keep_paths.extend(
                [os.path.join(base, "vision"), os.path.join(base, "on_error")]
            )
        cleanup = reconcile_outdir(
            args.outdir,
            keep_files=artifact_files(args.outdir, kept, manifest),
            keep_images=kept_images,
            keep_stems={os.path.splitext(name)[0] for name in kept},
            keep_paths=keep_paths,
            manifest=manifest,
        )
        log.info(
            "默认输出目录 %s：已清理无关文件 %d 个、无关目录 %d 个（保留本轮产物与输入）",
            args.outdir,
            cleanup.files,
            cleanup.dirs,
        )
        save_manifest(args.outdir, manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
