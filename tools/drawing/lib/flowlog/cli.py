"""命令行：参数表、`FlowOptions` 组装、遥测注解接线、`main`。

与渲染逻辑分离：库调用方直接构造 `FlowOptions` 调 `render_flow`，不必过 CLI。
参数默认值就是文档里承诺的默认值，改默认值要同步 README。"""

from __future__ import annotations


import argparse
import io
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .cache import flow_key, lookup, remember_single, restore, single_trace
from .logparse import scan_tasks

from .media import export_scene_images

from .model import _fmt_ts

from .notes import stale_summary

from .paths import (
    DEFAULT_OUTDIR,
    REPO_ROOT,
    reconcile_outdir,
    should_reconcile_default_outdir,
)

from .render import FlowOptions, FlowResult, _log_basename, _pick_subdir, render_flow

from .stale import VERSION_SOURCE_CLI, VERSION_SOURCE_TELEMETRY

log = logging.getLogger("tools.flow_from_log")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%H:%M:%S",
        "%H:%M",
    ):
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if fmt.startswith("%H"):
            today = datetime.now().date()
            dt = dt.replace(year=today.year, month=today.month, day=today.day)
        return dt
    raise SystemExit(f"看不懂的时间格式：{s}")


def default_output_dir() -> str:
    """默认输出目录：仓库根的 temp/flow。"""
    return DEFAULT_OUTDIR


def _uses_default_outdir(args: argparse.Namespace) -> bool:
    """这次绘制是否落进默认产出目录：显式 `--out` 永远不算，`--outdir` 按路径判断。"""
    if args.out:
        return False
    return should_reconcile_default_outdir(args.outdir)


def _flat_inputs(*values: Any) -> list[str]:
    """把 `--vision` / `--on-error` 的单值或多值参数摊平成路径列表。"""
    out: list[str] = []
    for value in values:
        if isinstance(value, (list, tuple)):
            out.extend(str(item) for item in value if item)
        elif value:
            out.append(str(value))
    return out


def _default_vision(args: argparse.Namespace) -> str | None:
    """识别帧来源：`--vision` 优先；没给时取**日志同目录**的 `vision/`。

    本地画流程时 `vision/` 与日志同级（`<安装根>/debug/vision`）。不默认带上就等于"只画框、
    不画画面"，读图的人看不出当时停在哪一页（用户原话："有 debug/vision 啊，画得还是不完整"）。
    代价可控：`VisionIndex` 先只按文件名建索引，真正要画的帧才解码；本机 7062 张的目录整张图
    多花约 1 s（实测 8.2 s vs 7.3 s）。不想要画面用 `--no-thumbs`。
    """
    if args.vision:
        return _pick_subdir(args.vision, "vision")
    log_path = getattr(args, "log", None)
    if not isinstance(log_path, str) or not log_path or log_path == "-":
        return None
    candidate = os.path.join(os.path.dirname(os.path.abspath(log_path)), "vision")
    return candidate if os.path.isdir(candidate) else None


def _default_on_error(args: argparse.Namespace) -> str | None:
    """现场图来源：`--on-error` 优先；没给时取**日志同目录**的 `on_error/`。

    本地画流程时日志就在 `<安装根>/debug/maafw.log`，`on_error/` 与它同级。不默认带上就等于
    "旁边明明有现场图，图上一张都不贴、也不说为什么"（实测用户就是这样跑的：
    `flow D:/MaaAshArms/debug/maafw.log --task-id 200000228`，还以为是工具没画）。
    带上之后：窗口内有图就贴，没有就由注记说清"包里的那些属于另一次失败"。
    """
    if args.on_error:
        return _pick_subdir(args.on_error, "on_error")
    vision = getattr(args, "vision", None)
    if vision:
        # 显式给了 --vision：先取它同级的 on_error——那份图与这批画面同源，
        # 比"日志同目录"更可信（日志可能已经被复制到别处）
        resolved = _pick_subdir(vision, "vision")
        candidates = resolved if isinstance(resolved, (list, tuple)) else [resolved]
        for candidate in candidates:
            if isinstance(candidate, str):
                sibling = os.path.join(os.path.dirname(candidate), "on_error")
                if os.path.isdir(sibling):
                    return sibling
    log_path = getattr(args, "log", None)
    if not isinstance(log_path, str) or not log_path or log_path == "-":
        return None
    candidate = os.path.join(os.path.dirname(os.path.abspath(log_path)), "on_error")
    return candidate if os.path.isdir(candidate) else None


def build_flow_options(args: argparse.Namespace) -> FlowOptions:
    """命令行参数 → FlowOptions（库调用方可以直接构造，不必过 CLI）。"""
    return FlowOptions(
        t_from=parse_time(args.t_from),
        t_to=parse_time(args.t_to),
        task_id=args.task_id,
        px=args.pid,
        keep_internal=args.keep_internal,
        anchor=args.anchor,
        cut_on=args.cut_on,
        collapse=args.collapse,
        repeat_threshold=args.repeat_threshold,
        min_round_len=args.min_round_len,
        miss_min=args.miss_min,
        miss_max=args.miss_max,
        max_rounds=args.max_rounds,
        ports=args.ports,
        cols_per_band=args.cols_per_band,
        parents=args.parents,
        overlay=args.overlay,
        overlay_min=args.overlay_min,
        stale_check=args.stale_check,
        version=args.version,
        version_source=VERSION_SOURCE_CLI if args.version else "",
        vision=_default_vision(args),
        on_error=_default_on_error(args),
        thumbs=args.thumbs,
        thumb_height=args.thumb_height,
        box_width=args.box_width,
        box_height=args.box_height,
        gap_y=args.gap_y,
        gap_error=args.gap_error,
        gap_x=args.gap_x,
        font_size=args.font_size,
        scale=args.scale,
        title=args.title,
    )


def _telemetry_module():
    """延迟 import `tools.sentry.lib.telemetry_index`。

    `telemetry_index` 反过来要用 `tools.sentry.lib.evidence`，而 `evidence` 在模块级 import
    `tools.drawing.lib.flow_cases`——所以只能在真正要用遥测时才把它拉进来，避免 import 环。
    直接跑本文件（`python tools/drawing/cli.py flow`）时仓库根不在 `sys.path` 上，这里补一次。
    """
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from tools.sentry.lib import telemetry_index

    return telemetry_index


def apply_telemetry(args, options: FlowOptions) -> bool:
    """按 CLI 开关把遥测关联灌进 `options`；返回 False = `--telemetry-only` 已处理完、不该再画图。

    只在开关打开时联网（`--telemetry-offline` 除外）。刷新失败向上传播并阻止绘图。
    """
    module = _telemetry_module()
    annotation = module.annotate(
        args.log,
        offline=args.telemetry_offline,
        issue=args.telemetry_issue,
        task_id=options.task_id,
        days=args.telemetry_days,
        gap=args.telemetry_gap,
        max_age=getattr(args, "telemetry_max_age", 300.0),
        force=getattr(args, "telemetry_refresh", False),
        timeout=getattr(args, "telemetry_timeout", 30.0),
    )
    if annotation.notes:
        options.extra_notes = list(annotation.notes)
    if annotation.chosen:
        options.issue = annotation.chosen
    if annotation.chosen and annotation.card is not None:
        options.issue_title = annotation.card.title
        if annotation.card.label:
            options.ui_task = annotation.card.label
    if options.version is None and annotation.version:
        options.version = annotation.version
        options.version_source = VERSION_SOURCE_TELEMETRY
    for warning in annotation.warnings:
        log.info("提示：%s", warning)
    if args.telemetry_only:
        module.format_matches(annotation.matches, sys.stdout)
        return False
    return True


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description="maafw.log → 实际执行流程图（横向=轮次、纵向=轮内顺序；"
        "默认输出到仓库根的 temp/flow/）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "log",
        help="maafw.log 路径（也可以是 MFA 导出的 zip 里的那份，见 --vision 的说明）",
    )
    ap.add_argument(
        "--vision",
        action="append",
        default=None,
        help="vision 目录，或 MFA 导出包（zip / 目录里的多个 archive-partNN.zip），或它们的父目录（如 debug/）；"
        "**默认取日志同目录的 `vision/`**（本地 debug/ 旁边就有），不想要画面用 --no-thumbs；"
        "可重复给本选项，每次一个路径",
    )
    ap.add_argument(
        "--on-error",
        dest="on_error",
        action="append",
        default=None,
        help="on_error 目录或导出包（可选；可重复给本选项，每次一个路径；默认取**日志同目录**的 `on_error/`，没有才退到 "
        "--vision 同级的那个）：给超时/失败框贴现场图。给了 `--vision` 却没给本参数时，"
        "不会因为默认值把 --vision 指到别处的那份盖掉",
    )
    ap.add_argument(
        "--out",
        default=None,
        help=f"输出 PNG（默认 {DEFAULT_OUTDIR}/<日志名>_<时间戳>.png；使用默认目录时画完后"
        "按本轮对账清理无关文件，显式指定 --out 时不清空）",
    )
    ap.add_argument(
        "--outdir",
        default=None,
        help=f"只改输出目录（默认 {DEFAULT_OUTDIR}；指向默认目录时画完后按本轮对账清理"
        "无关文件，指向别处不清空）",
    )
    ap.add_argument(
        "--from",
        dest="t_from",
        default=None,
        help="起始时间，支持 'HH:MM:SS' 或完整时间戳",
    )
    ap.add_argument("--to", dest="t_to", default=None, help="结束时间")
    ap.add_argument("--task-id", type=int, default=None, help="只看某个 task_id")
    ap.add_argument(
        "--pid",
        type=str,
        default=None,
        help="只看某个进程（`Px<pid>` 形态），与 --task-id 一起用于区分跨进程复用的任务编号",
    )
    ap.add_argument(
        "--anchor", default=None, help="手动指定循环锚点（只影响分轮，默认自动）"
    )
    ap.add_argument(
        "--cut-on",
        default=None,
        help="手动指定分轮节点，逗号分隔（默认自动：父节点里重复出现的；只有一轮时再取最高频节点）",
    )
    ap.add_argument(
        "--collapse",
        type=int,
        default=3,
        help="连续同名节点折叠为 ×N 的阈值（默认 3，1=不折叠）",
    )
    ap.add_argument(
        "--repeat-threshold",
        type=int,
        default=2,
        help="出现次数 >= N 视为重要节点（左下出/右上进，默认 2）",
    )
    ap.add_argument(
        "--min-round-len", type=int, default=2, help="一轮至少多少步（默认 2）"
    )
    ap.add_argument(
        "--miss-min",
        type=int,
        default=5,
        help="连续未命中几次才画成聚合框（默认 5，0=全部显示）",
    )
    ap.add_argument(
        "--miss-max",
        type=int,
        default=8,
        help="每轮最多画几个未命中聚合框（默认 8，0=不限）",
    )
    ap.add_argument("--max-rounds", type=int, default=40, help="最多画多少轮")
    ap.add_argument(
        "--ports",
        choices=["pos", "role"],
        default="pos",
        help="端口规则：pos=按方向（竖直相邻上入下出、水平相邻左入右出，默认）；"
        "role=按节点角色（重要节点左下出/右上进，父节点左下出/右下进）",
    )
    ap.add_argument(
        "--cols-per-band",
        type=int,
        default=0,
        help="一行放几轮；默认 0 = 不换行，空间不够就一直往右延伸",
    )
    ap.add_argument(
        "--keep-internal",
        action="store_true",
        help="保留 agent 内联识别（recognition/OCR/<uuid>）",
    )
    ap.add_argument("--no-thumbs", dest="thumbs", action="store_false", help="不贴截图")
    ap.add_argument(
        "--no-parents",
        dest="parents",
        action="store_false",
        help="框里不写父节点那一行。父节点 = **本轮的派发者**（来自 Node.NextList 事件），"
        "不是配置里的层级：next 是有序候选集，同一节点可被多处派发，所以是调用图不是树",
    )
    ap.add_argument(
        "--no-overlay",
        dest="overlay",
        action="store_false",
        help="不合并重复轮次。默认把**连续、同形、整轮无截图且无失败框**的轮次并成一列"
        "（列头写「第 a–b 轮 · ×N」，右侧橙条标出），图因此窄很多；"
        "要看逐轮时间就关掉它",
    )
    ap.add_argument(
        "--overlay-min",
        type=int,
        default=2,
        help="连续几轮同形才合并（默认 2；0 或 1 等于关闭）",
    )
    ap.add_argument(
        "--no-stale-check",
        dest="stale_check",
        action="store_false",
        help="不查「节点疑似过时」。默认取日志里的「资源版本：vX.Y.Z」（MFA 自己报的；"
        "安装目录名不带版本、更新后也是错的，不作来源）。再看该节点所在 pipeline 模块在那个版本"
        "之后有没有提交；有就把节点名标成「疑似过时」。只标疑似，不判断节点本身有没有变。"
        "日志里没有「资源版本」那行时不做这项检查，注记会写明原因",
    )
    ap.add_argument(
        "--version",
        default=None,
        help="手动指定资源版本（vX.Y.Z）作为「疑似过时」的基线；不传时优先取日志里的"
        "「资源版本：vX.Y.Z」，再到同装 MFA 日志、安装根 interface.json，最后到遥测证据包 "
        "evidence.json 的 release",
    )
    ap.add_argument(
        "--telemetry",
        dest="telemetry",
        action="store_true",
        default=None,
        help="画本地包时关联遥测问题（默认开）：按日志里的失败节点在本地遥测库里反查，"
        "把问题号/次数/release 写进注记，并用那个 release 当「疑似过时」基线。"
        "`--list` / `--list-tasks` / `--list-reco` 默认不关联，要关联显式加本参数",
    )
    ap.add_argument(
        "--no-telemetry", dest="telemetry", action="store_false", help="不关联遥测（纯离线）"
    )
    ap.add_argument(
        "--telemetry-offline",
        action="store_true",
        help="只读本地遥测库、不联网刷新（库不存在时就不反查）",
    )
    ap.add_argument(
        "--telemetry-issue", default=None, help="指定问题号（如 PYTHON-2X），不再自动反查"
    )
    ap.add_argument(
        "--telemetry-days", type=int, default=14, help="本地遥测库保留最近 N 天（默认 14）"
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
        "0 = 每次刷新）。调图时一分钟跑一条命令，这 5.7 s 全是等同一份数据",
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
        "--telemetry-only", action="store_true", help="只打印反查到的遥测问题，不画图"
    )
    ap.add_argument(
        "--thumb-height", type=int, default=132, help="截图高度 px（默认 132）"
    )
    ap.add_argument("--box-width", type=int, default=470)
    ap.add_argument("--box-height", type=int, default=66)
    ap.add_argument(
        "--gap-y", type=int, default=36, help="同一列里相邻框的间距（默认 36）"
    )
    ap.add_argument(
        "--gap-error",
        type=int,
        default=64,
        help="未命中/异常框相邻时的间距（默认 64，别挤在一起）",
    )
    ap.add_argument("--gap-x", type=int, default=120, help="列间距（默认 120）")
    ap.add_argument("--font-size", type=int, default=16)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--title", default=None)
    ap.add_argument("--list", action="store_true", help="只打印解析出的步骤，不画图")
    ap.add_argument(
        "--list-reco",
        action="store_true",
        help="只打印识别记录时间线（时间 / Px / reco_id / 节点 / 算法 / 命中情况 / 指标），不画图",
    )
    ap.add_argument(
        "--list-tasks",
        action="store_true",
        help="只列出日志里的所有任务实例（进程 / task_id / 实例 / 入口 / 起止 / 步数），不画图。"
        "同一编号会跨进程或重启复用，用 --pid、--task-id 和 --from/--to 缩小范围；"
        "这两个过滤在列表模式同样生效",
    )
    ap.add_argument(
        "--mermaid", action="store_true", help="额外输出同名 .mmd（Mermaid 文本流程图）"
    )
    ap.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别（默认 INFO）",
    )
    ap.add_argument(
        "--log-file",
        default=None,
        help="日志文件路径（默认按运行时间戳建 temp/logs/flow_from_log_<时间戳>_<pid>.log）；"
        "传 none / 空 只走控制台",
    )
    ap.set_defaults(
        thumbs=True, parents=True, overlay=True, stale_check=True
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    # 保持终端现有编码，无法编码的字符替换，而非让 --list 中途抛 UnicodeEncodeError。
    # 只处理可重配置的文本流，避免影响库调用或测试注入的 StringIO。
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    parser = create_argument_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments)
    supplied = {token.split("=", 1)[0] for token in arguments if token.startswith("--")}
    list_mode = args.list or args.list_tasks or args.list_reco
    explicit_telemetry = args.telemetry
    if args.telemetry is None:
        # 列表类模式只读日志、只打印，不画图；默认不碰遥测库——刷新一次要几秒到几分钟，
        # 而列表结果（步骤 / 识别记录 / 任务清单）不依赖遥测。要关联就显式加 --telemetry。
        # `--telemetry-offline` / `--telemetry-issue` 是显式遥测意图（offline 尤其承诺
        # "读本地库、不联网"），保留它们生效；`--telemetry-refresh` 会联网刷新，见下面的冲突检查。
        args.telemetry = (
            bool(supplied & {"--telemetry-offline", "--telemetry-issue"})
            if list_mode
            else True
        )
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from tools._cli_args import check_explicit_args

    check_explicit_args(parser, arguments, conflicts=(
        ("--telemetry", "--no-telemetry"),
        ("--telemetry-refresh", "--telemetry-offline"),
        ("--list", "--list-tasks", "--list-reco", "--telemetry-only"),
        ("--no-overlay", "--overlay-min"),
        ("--no-stale-check", "--version"),
        *(("--no-telemetry", flag) for flag in ("--telemetry-only", "--telemetry-issue", "--telemetry-refresh")),
    ))
    if list_mode and explicit_telemetry is None and "--telemetry-refresh" in supplied:
        # 刷新会联网并改写本地库；列表模式默认不关联遥测，单独给 --telemetry-refresh
        # 说明用户以为它会生效。直接报错，别静默忽略或越权联网。
        parser.error(
            "--telemetry-refresh 会联网刷新遥测库，而 --list/--list-tasks/--list-reco "
            "默认不关联遥测；要刷新并关联请显式加 --telemetry"
        )
    from tools._logging import configure_tool_logging

    _, log_path = configure_tool_logging(
        "flow_from_log", log_file=args.log_file, level=args.log_level
    )
    if log_path:
        log.info("日志 → %s", log_path)
    options = build_flow_options(args)

    if args.telemetry_only and not args.telemetry:
        log.error("--telemetry-only 要开着遥测（别同时给 --no-telemetry）。")
        return 1
    if args.telemetry:
        try:
            if not apply_telemetry(args, options):
                return 0
        except (RuntimeError, OSError, ImportError) as exc:
            log.error("遥测刷新失败，已停止绘图（未使用旧库回退）：%s", exc)
            return 1

    if args.list_tasks:
        tasks = scan_tasks(args.log, options.t_from, options.t_to)
        # `--pid` / `--task-id` 在列表模式也要生效：帮助里让用户用这两个参数唯一定位，
        # 之前只传给了 render_flow，`--list-tasks` 会静默列出别的进程/任务。
        if options.px:
            tasks = [task for task in tasks if task.px == options.px]
        if options.task_id is not None:
            tasks = [task for task in tasks if task.task_id == options.task_id]
        if not tasks:
            if options.px or options.task_id is not None:
                log.error(
                    "没有匹配 --pid / --task-id 的任务（日志里至少要有该任务的 "
                    "PipelineTask node done 或 Node.PipelineNode 终态）。"
                )
            else:
                log.error(
                    "日志里没有任何任务（没有 PipelineTask node done、Node.PipelineNode 终态"
                    "或对应的任务开始记录）。"
                )
            return 1
        head = (
            f"{'进程':<9} {'task_id':>9} {'实例':>4}  {'步数':>4}  "
            f"{'开始':<23} {'结束':<23} 入口"
        )
        print(head)
        print("-" * len(head))
        for t in tasks:
            print(
                f"{t.px:<9} {t.task_id:>9} {t.instance:>4}  {t.steps:>4}  "
                f"{_fmt_ts(t.first_ts):<23} {_fmt_ts(t.last_ts):<23} {t.entry}"
            )
        print(
            f"\n共 {len(tasks)} 个任务。多进程日志里同一 task_id 会出现在不同进程下；"
            f"同一进程重启后也会复用，按 `实例` 列区分，画图时用 `--from`/`--to` 圈定。"
        )
        return 0

    extra = hit = None
    outdir = args.outdir or DEFAULT_OUTDIR
    target = args.out
    if not list_mode and _uses_default_outdir(args) and os.path.isfile(args.log):
        # 同秒内画不同任务也不能覆盖上一张还没入缓存的图。
        base = f"{_log_basename(args.log)}_{datetime.now():%Y%m%d-%H%M%S}"
        candidate = os.path.join(outdir, base + '.png')
        suffix = 0
        while os.path.lexists(candidate):
            suffix += 1
            candidate = os.path.join(outdir, f'{base}-{suffix}.png')
            target = candidate
        try:
            extra = single_trace(args.log, options)
            hit = lookup(outdir, flow_key(extra, options, single=True), args.mermaid)
        except OSError as exc:
            log.warning('读取缓存失败，正常绘制：%s', exc)
    try:
        result = render_flow(
            args.log,
            trace_extra=extra,
            existing=str(hit[0]) if hit else None,
            recorded_stages=hit[1]['record']['trace_stages'] if hit else None,
            out=target,
            outdir=args.outdir,
            options=options,
            mermaid=args.mermaid,
            list_only=args.list,
            list_reco=args.list_reco,
        )
    except ValueError as exc:
        log.error("错误：%s", exc)
        return 1
    except ModuleNotFoundError as exc:
        log.error("错误：%s", exc)
        return 1

    if args.list:
        print(result)
        return 0

    if args.list_reco:
        print(result)
        return 0

    assert isinstance(result, FlowResult)
    if hit and result.skipped:
        rec = restore(hit, outdir, hit[1]['name'], None, args.mermaid)
        result.path, result.mermaid = rec['path'], rec['mermaid']
        for field in ('width', 'height', 'steps', 'boxes', 'rounds', 'columns', 'overlay_groups'):
            setattr(result, field, rec[field])
        result.trace_stages = rec['trace_stages']
    image_dir = os.path.dirname(os.path.abspath(result.path))
    image_stem = os.path.splitext(os.path.basename(result.path))[0]
    names: list[str] = []
    try:
        if not result.skipped:
            names = export_scene_images(image_dir, image_stem, result.scene_images)
    except (OSError, ValueError) as exc:
        log.warning("提示：现场图复制失败（%s），本次只出流程图：%s", exc, image_dir)
    else:
        if names:
            log.info(
                "现场图：%d 张 → %s", len(names), os.path.join(image_dir, "images")
            )
    if _uses_default_outdir(args):
        outdir = args.outdir or DEFAULT_OUTDIR
        keep_files = {os.path.basename(result.path)}
        if result.mermaid:
            keep_files.add(os.path.basename(result.mermaid))
        cleanup = reconcile_outdir(
            outdir,
            keep_files=keep_files,
            keep_images=names,
            keep_stems={image_stem},
            keep_paths=[
                args.log,
                args.log_file,
                *_flat_inputs(args.vision, args.on_error, options.vision, options.on_error),
            ],
            manifest=None,
        )
        if result.trace_stages:
            remember_single(Path(outdir), dict(origin='flow', name=os.path.basename(result.path),
                trace_stages=result.trace_stages, width=result.width, height=result.height,
                steps=result.steps, boxes=result.boxes, rounds=result.rounds,
                columns=result.columns, overlay_groups=result.overlay_groups))
        log.info(
            "默认输出目录 %s：已清理无关文件 %d 个、无关目录 %d 个（保留本轮产物与输入）",
            outdir,
            cleanup.files,
            cleanup.dirs,
        )
    merged = (
        f"（{result.overlay_groups} 段重复已合并 → {result.columns} 列）"
        if result.overlay_groups
        else ""
    )
    print(
        f"步骤 {result.steps}（折叠后 {result.boxes} 个框）/ 轮次 {result.rounds}{merged}"
        f" → {result.path}  ({result.width}×{result.height})"
    )
    # 「疑似过时」命中：画完图后显式打一行（notes 里也有，但那是 stderr 的注记）
    summary = stale_summary(result.stale)
    if summary:
        log.info(summary)
    if result.truncated_start:
        log.info(
            "提示：日志第一行晚于 --from，这份日志只包含了窗口的后半段（遥测附件只带 tail），"
            "窗口开头的过程不在图里"
        )
    for note in result.notes:
        # 与图上第二行同一批注记：终端里再打一遍，免得只看 stdout 的人漏掉读图前提
        log.info("提示：%s", note.text)
    if result.mermaid:
        print(f"mermaid → {result.mermaid}")
    return 0
