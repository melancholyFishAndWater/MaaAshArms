"""跨版本速度报告：把「任务 × 版本」的耗时聚合变成可读的表与对比判定。

``fetch --field "p50(span.duration)" ...`` 取回的聚合行（`temp/speed/*.json`）是
「任务 × 版本」两维的矩阵。本模块做三件事，每件对应一个命令行开关：

1. **截断**（``--last N``，默认 5）：只保留最近 N 个版本。全量 434 行的矩阵没人读，
   实测最近 5 版是 55 行；x 轴按版本号排序而不是按出现顺序，跳号的版本（beta.39-ci.*
   之类）保持在其真实位置。
2. **样本量门槛**（``--min-count``，默认 5）：p50 在 ``n=1`` 时没有稳定含义（实测相邻版本
   波动中位数 95.4%、最大 11737%），不足门槛的版本**输出留空而不是给数字**——空着比
   画一条假趋势诚实。门槛不删行，行还在表里，只是标 ``样本不足``。
3. **重构前后对比**（``--compare A..B``）：输出两版的 p50/p95 比值与判定
   （改善 / 变慢 / 噪声内）。判据来自 FrontierRefactor 的教训：1080 次重构里 21.9% 的
   "提升"落在测量噪声内，必须把 "noise-bound" 与 "变慢" 分开报。

为未来用户量增长留的余地（当前 25 任务 × 39 版本，装机量小、样本稀疏）：

- ``min-count`` 是参数而不是常量：样本上来后调高门槛即可，报告结构不变。
- 判定阈值 ``NOISE_FACTOR`` 是参数：样本多后可以收紧到 1.1 或 1.05。
- 表格输出与绘图输出共用同一份 ``SpeedReport`` 数据类，用户量大了以后再加
  ``--format`` 出口不需要动判定逻辑。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

try:
    from .config import CONFIG
except ImportError:
    from lib.config import CONFIG

try:
    from .report_common import (
        load_artifact,
        module_summary,
        release_version_key,
        row_count,
        task_alias_map,
        version_label,
        write_console_table,
    )
except ImportError:
    from lib.report_common import (
        load_artifact,
        module_summary,
        release_version_key,
        row_count,
        task_alias_map,
        version_label,
        write_console_table,
    )

# 默认样本量门槛：低于它的版本给「样本不足」。**默认 2 是被实测数据定的**：
# 30 天窗口里 434 个业务格子有 61.5% 是 n=1、只有 10.4% 达到 n≥5；门槛定 5 等于什么都不显示。
# 未来用户量上来后按 config.json 的 min_samples 同步调即可（这里刻意不读 config，
# 因为速度与失败率的口径不同——耗时阈值要跟着平台噪声调，不跟业务口径走）。
DEFAULT_MIN_COUNT = 2

# 截断窗口：只看最近 N 个版本。全量 434 行没人读；默认 8 版是实测里唯一还能看到
# 一些 n≥3 数据的窗口（最近 5 版全是 n=1~2）。0 = 全部。
DEFAULT_LAST = 8

# 噪声判定：新版 p50 与旧版比值落在 [1/NOISE_FACTOR, NOISE_FACTOR] 内算"噪声内"。
# FrontierRefactor 的教训：21.9% 的"提升"其实是噪声，必须与"变慢"分开报。
# 样本量上来后可收紧到 1.1（前两个数字就是按这个量级预留给参数的）。
DEFAULT_NOISE_FACTOR = 1.15

# 对比判定要求两侧样本都比 min_count 更足（默认 3）。理由见 CompareVerdict：
# 实测 Gift 从 128.4s 到 801ms 判出 0.01x「改善」，但两侧只有 n=4 / n=3——那几趟
# 跑的很可能不是同一关卡。样本不够时给「证据不足」而不是方向。
DEFAULT_COMPARE_MIN_COUNT = 3

MEASUREMENT_SPEED = "task_speed_op"
DURATION_COLUMNS = ("p50(span_duration)", "p95(span_duration)", "avg(span_duration)")


# ---------------------------------------------------------------- 数据模型


@dataclass(frozen=True)
class SpeedCell:
    """一个「任务 × 版本」格子的耗时与样本量。"""

    task: str
    version: str          # 展示用短标签，如 v1.0.0-beta.49
    p50: float
    p95: float
    avg: float
    count: int
    release: str = ""     # 原始 release 串；排序键只能从它算（RELEASE_PATTERN 带包名前缀）
    execution_class: str = "unknown"

    @property
    def enough_samples(self) -> bool:
        return self.count >= 0 and self.count > 0

    @property
    def sort_key(self) -> tuple | None:
        return release_version_key(self.release) if self.release else None


@dataclass(frozen=True)
class CompareVerdict:
    """两版耗时的比值判定：改善 / 变慢 / 噪声内 / 证据不足。

    ``verdict`` 的 ``insufficient`` 是第四种：两侧样本有一边低于 ``compare_min_count`` 时，
    比值算出来了也不能当结论——实测 ``Gift`` 从 128.4s 到 801ms（0.01x）看着像快了 160 倍，
    但两边样本只有 n=4 / n=3，更可能是那几趟跑的不是同一关卡。样本不够时**不硬给方向**。
    """

    task: str
    base_version: str
    new_version: str
    base_p50: float
    new_p50: float
    base_p95: float
    new_p95: float
    ratio: float
    verdict: str          # improved | regressed | noise | insufficient
    base_count: int = 0
    new_count: int = 0

    @property
    def enough_samples(self) -> bool:
        return self.verdict != "insufficient"

    @property
    def verdict_label(self) -> str:
        return {
            "improved": "改善",
            "regressed": "变慢",
            "noise": "噪声内",
            "insufficient": "证据不足",
        }[self.verdict]


@dataclass(frozen=True)
class SpeedReport:
    """一份速度报告：截断后的矩阵 + 对比判定。表格与绘图共用它。"""

    tasks: tuple[str, ...]
    versions: tuple[str, ...]                  # 排序后的版本标签（升序）
    cells: dict[tuple[str, str], SpeedCell]
    min_count: int
    noise_factor: float
    compare_min_count: int = DEFAULT_COMPARE_MIN_COUNT
    compares: tuple[CompareVerdict, ...] = field(default_factory=tuple)
    skipped_versions: tuple[str, ...] = field(default_factory=tuple)   # 无法解析版本号的 release
    population: str = "completed"
    excluded: tuple[dict, ...] = field(default_factory=tuple)
    duplicate_rows_removed: int = 0

    def cell(self, task: str, version: str) -> SpeedCell | None:
        return self.cells.get((task, version))

    def release_of(self, version: str) -> str:
        """版本标签对应的完整 Release；过滤后某版本没有格子时返回空串。

        ``report.versions`` 是过滤前按全量数据算的版本轴，``--task`` 过滤后
        某些版本可能只剩空列；JSON/图表的版本轴不能因此抛 StopIteration。
        """
        for cell in self.cells.values():
            if cell.version == version:
                return cell.release
        return ""

    def enough(self, cell: SpeedCell) -> bool:
        return cell.count >= self.min_count


# ---------------------------------------------------------------- 解析


def _is_system_row(task: str) -> bool:
    """框架伪任务（`连接` / `开始前脚本` / `性能基准` / `结束后脚本`）不是用户任务。

    `task-failure` 用 `config.json` 的 `system_labels` 排掉同一批名字，这里复用同一份配置，
    免得两处口径分叉（它们耗时恒为毫秒级，混进任务表会把"哪个任务变慢了"读错）。
    私有 span 前缀也读 `ignored_prefixes`，MFA / MaaFwApp / MXU 换客户端时只改配置。
    """
    if any(task.startswith(prefix) for prefix in CONFIG.ignored_prefixes):
        return True
    return task in CONFIG.system_labels or task in CONFIG.ignored_descriptions


def _row_signature(row: dict) -> tuple:
    """去重键：时长列按 12 位有效数字归一化，其余字段按类型 + 值精确比较。

    `math.isclose(rel_tol=1e-12)` 本来就是为浮点序列化末位误差留的；用格式化后的
    字符串做键，避免 O(n²) 两两比较（4000 行时原实现要 50s 以上）。
    """
    parts: list[tuple] = []
    for key in sorted(row):
        value = row[key]
        if (
            key in DURATION_COLUMNS
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
        ):
            parts.append((key, "number", format(float(value), ".12g")))
        elif isinstance(value, (dict, list, tuple)):
            parts.append(
                (key, type(value).__name__, json.dumps(value, ensure_ascii=False, sort_keys=True))
            )
        else:
            parts.append((key, type(value).__name__, value))
    return tuple(parts)


def _unique_duration_rows(rows: Sequence[dict]) -> list[dict]:
    """只去除全部字段相同的返回行；浮点允许序列化末位误差，不累加计数。"""
    unique: list[dict] = []
    seen: set[tuple] = set()
    for row in rows:
        signature = _row_signature(row)
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(row)
    return unique


def _release_labels(rows: Sequence[dict]) -> dict[str, str]:
    groups: dict[str, set[str]] = {}
    for row in rows:
        release = row.get("release")
        if isinstance(release, str) and (label := version_label(release)):
            groups.setdefault(label, set()).add(release)
    # 短标签有碰撞时使用完整 release，包含 GUI 和 CI 后缀，不依赖行顺序。
    return {release: label if len(releases) == 1 else release
            for label, releases in groups.items() for release in releases}


def _unparseable_releases(rows: Sequence[dict]) -> tuple[str, ...]:
    """输入里 `version_label()` 解析不出的 release（去重、排序）。

    这些行不会进 `cells`，以前连 `skipped_versions` 里都没有——整版数据静默消失。
    """
    names: set[str] = set()
    for row in rows:
        release = row.get("release")
        task = row.get("description")
        if (
            isinstance(release, str)
            and release
            and isinstance(task, str)
            and task
            and not _is_system_row(task)
            and version_label(release) is None
        ):
            names.add(release)
    return tuple(sorted(names))


def parse_duration_rows(
    rows: Sequence[dict], *, population: str = "completed", dedupe: bool = True
) -> dict[tuple[str, str], SpeedCell]:
    """把聚合行变成 {(任务, 版本标签): SpeedCell}；系统伪任务与解析不出版本号的行丢弃。"""
    cells: dict[tuple[str, str], SpeedCell] = {}
    labels = _release_labels(rows)
    for row in _unique_duration_rows(rows) if dedupe else rows:
        task = row.get("description")
        release = row.get("release")
        if not task or not release:
            continue
        if _is_system_row(task):
            continue
        execution = row.get("execution_class", "unknown")
        if execution not in {"completed", "daily_skipped", "failed", "aborted"}:
            execution = "unknown"
        # status=ok 只证明框架返回，不证明实际执行了业务。
        if population == "completed" and execution != "completed":
            continue
        label = labels.get(release)
        if label is None:
            continue
        count = row_count(row) or 0
        p50 = _duration(row, "p50(span_duration)")
        p95 = _duration(row, "p95(span_duration)")
        avg = _duration(row, "avg(span_duration)")
        if p50 is None:
            continue
        if (task, label) in cells:
            raise ValueError(f"{task}/{label}: 重复聚合行，不能合并分位数；请在取数前按所需执行类别聚合")
        cells[(task, label)] = SpeedCell(
            task=task, version=label, p50=p50,
            p95=p95 if p95 is not None else p50,
            avg=avg if avg is not None else p50,
            count=count,
            release=release,
            execution_class=execution,
        )
    return cells


def _duration(row: dict, key: str) -> float | None:
    """取一个耗时聚合列；Sentry 对毫秒级 span 会返回秒（实测 p50=1.166 对应 1.17ms），
    这里不做单位换算，报告头部标注原始单位即可。"""
    value = row.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def sort_versions(cells: dict[tuple[str, str], SpeedCell]) -> tuple[list[str], tuple[str, ...]]:
    """按语义排序版本标签；返回 (排好的标签, 解析不出排序键的标签)。

    排序键从**原始 release** 算（`RELEASE_PATTERN` 带 `包名@` 前缀，喂短标签会全部失配
    从而退化成字典序——那样 `beta.7` 会排到 `beta.49` 后面）。解析不出的排到最后保持字典序。
    """
    keys: dict[str, tuple | None] = {}
    for (_task, version), cell in cells.items():
        keys.setdefault(version, cell.sort_key)
    parsed = sorted(
        ((key, label) for label, key in keys.items() if key is not None),
    )
    unparsed = sorted(label for label, key in keys.items() if key is None)
    return [label for _key, label in parsed] + unparsed, tuple(unparsed)


def build_speed_report(
    rows: Sequence[dict],
    *,
    last: int = DEFAULT_LAST,
    min_count: int = DEFAULT_MIN_COUNT,
    noise_factor: float = DEFAULT_NOISE_FACTOR,
    compare_min_count: int = DEFAULT_COMPARE_MIN_COUNT,
    task_filter: str | None = None,
    compare: str | None = None,
    population: str = "completed",
) -> SpeedReport:
    """从聚合行构建报告：解析 → 排序 → 截断 → 组装。"""
    if population not in {"completed", "all"}:
        raise ValueError("population 必须是 completed 或 all")
    original_count = len(rows)
    rows = _unique_duration_rows(rows)
    labels = _release_labels(rows)
    cells = parse_duration_rows(rows, population=population, dedupe=False)
    excluded = []
    aliases = task_alias_map() if task_filter else {}
    wanted_filter = {aliases.get(t.strip().casefold(), t.strip()) for t in task_filter.split(",")} if task_filter else None
    for row in rows:
        task = row.get("description")
        label = labels.get(row.get("release", ""))
        if not task or not label or _is_system_row(task) or (wanted_filter is not None and task not in wanted_filter):
            continue
        execution = row.get("execution_class", "unknown")
        if population == "completed" and execution != "completed":
            excluded.append({"task": task, "version": label, "execution_class": execution
                             if execution in {"daily_skipped", "failed", "aborted"} else "unknown",
                             "count": row_count(row) or 0})

    tasks = sorted({task for task, _version in cells})
    if task_filter:
        aliases = task_alias_map()
        wanted = {
            aliases.get(item.casefold(), item)
            for item in (t.strip() for t in task_filter.split(","))
            if item
        }
        tasks = [task for task in tasks if task in wanted]

    all_versions, skipped = sort_versions(cells)
    versions = all_versions[-last:] if last > 0 else all_versions

    # `--last` 截掉的版本里只有旧数据的任务不能留空行 / 计入样本密度。
    visible_versions = set(versions)
    tasks = [
        task for task in tasks
        if any((task, version) in cells for version in visible_versions)
    ]

    kept = {
        (task, version): cell
        for (task, version), cell in cells.items()
        if task in tasks and version in versions
    }

    compares: tuple[CompareVerdict, ...] = ()
    if compare:
        compares = build_compares(kept, tasks, versions, compare, compare_min_count, noise_factor)

    return SpeedReport(
        tasks=tuple(tasks),
        versions=tuple(versions),
        cells=kept,
        min_count=min_count,
        noise_factor=noise_factor,
        compare_min_count=compare_min_count,
        compares=compares,
        skipped_versions=tuple(sorted(set(skipped) | set(_unparseable_releases(rows)))),
        population=population,
        excluded=tuple(excluded),
        duplicate_rows_removed=original_count - len(rows),
    )


def build_compares(
    cells: dict[tuple[str, str], SpeedCell],
    tasks: Sequence[str],
    versions: Sequence[str],
    compare: str,
    compare_min_count: int,
    noise_factor: float,
) -> tuple[CompareVerdict, ...]:
    """解析 ``A..B``（两个版本标签），对每个任务输出比值判定。

    判定要**两侧都过 `compare_min_count`** 才给方向，否则一律 `insufficient`。
    """
    if ".." not in compare:
        raise ValueError(f"--compare 需要 A..B 形式（两个版本标签），得到 {compare!r}")
    base_label, new_label = (part.strip() for part in compare.split("..", 1))
    if base_label not in versions or new_label not in versions:
        known = "、".join(versions)
        raise ValueError(
            f"--compare 的版本不在截断窗口内：{base_label} / {new_label}。窗口内可选：{known}"
        )

    verdicts: list[CompareVerdict] = []
    for task in tasks:
        base = cells.get((task, base_label))
        new = cells.get((task, new_label))
        if base is None or new is None:
            continue
        ratio = new.p50 / base.p50 if base.p50 > 0 else float("inf")
        enough = (base.count >= compare_min_count and new.count >= compare_min_count
                  and base.execution_class == new.execution_class == "completed")
        if not enough:
            verdict = "insufficient"
        elif ratio > noise_factor:
            verdict = "regressed"
        elif ratio < 1.0 / noise_factor:
            verdict = "improved"
        else:
            verdict = "noise"
        verdicts.append(
            CompareVerdict(
                task=task,
                base_version=base_label,
                new_version=new_label,
                base_p50=base.p50,
                new_p50=new.p50,
                base_p95=base.p95,
                new_p95=new.p95,
                ratio=ratio,
                verdict=verdict,
                base_count=base.count,
                new_count=new.count,
            )
        )
    return tuple(verdicts)


# ---------------------------------------------------------------- 输出


def format_ms(value: float) -> str:
    """毫秒值的人读格式：小于 1s 用 ms，否则用 s（保留 1 位小数）。"""
    if value >= 1000:
        return f"{value / 1000:.1f}s"
    return f"{value:.1f}ms"


def _cell_text(cell: SpeedCell | None, min_count: int) -> str:
    if cell is None:
        return "-"
    if cell.count < min_count:
        return f"n={cell.count}"
    return format_ms(cell.p50)


def _verdict_cell(verdict: CompareVerdict) -> str:
    """判定栏文字；证据不足时把两侧样本数一起打出来，省一次翻表。"""
    if verdict.verdict == "insufficient":
        return f"证据不足（n={verdict.base_count}/{verdict.new_count}）"
    return verdict.verdict_label


def _coverage(report: SpeedReport) -> tuple[int, int]:
    """窗口内 (够样本的格子数, 总格子数)。表格底部要如实报出来——
    当前装机量下样本极稀（实测 61.5% 是 n=1），不给这个数读者会以为空格是"没有这个版本"。
    """
    total = len(report.tasks) * len(report.versions)
    filled = sum(1 for cell in report.cells.values() if report.enough(cell))
    return filled, total


def write_console(report: SpeedReport, output) -> None:
    """表格：任务为行、版本为列，格子是 p50（样本不足标 n=N），另有对比判定表。"""
    _write_population(report, output)
    headers = ["任务", *[f"{version}" for version in report.versions]]
    rows: list[list[str]] = []
    for task in report.tasks:
        rows.append([task, *(_cell_text(report.cell(task, v), report.min_count) for v in report.versions)])
    write_console_table(headers, rows, output, right_aligned=set(range(1, len(headers))))
    _write_coverage(report, output)

    if report.compares:
        output.write(
            "\n重构前后对比（p50 比值；阈值 x{:.2f}；两侧都要 n≥{} 才给方向）\n".format(
                report.noise_factor, report.compare_min_count
            )
        )
        write_console_table(
            ["任务", "基线", "新版", "基线 p50", "新版 p50", "比值", "判定"],
            [
                [
                    c.task, c.base_version, c.new_version,
                    format_ms(c.base_p50), format_ms(c.new_p50),
                    f"{c.ratio:.2f}x", _verdict_cell(c),
                ]
                for c in report.compares
            ],
            output,
            right_aligned={3, 4, 5},
        )


def _write_coverage(report: SpeedReport, output) -> None:
    """底部提示样本密度与未解析版本；样本稀是当前常态，必须说出来而不是让读者自己发现。"""
    filled, total = _coverage(report)
    parts = [f"样本密度：{filled}/{total} 个格子达到 n≥{report.min_count}"]
    if report.skipped_versions:
        parts.append("无法解析版本号已排到最后：" + "、".join(report.skipped_versions))
    output.write("> " + "；".join(parts) + "\n")


def _write_population(report: SpeedReport, output) -> None:
    output.write(f"> 已核验去重的重复返回行：{report.duplicate_rows_removed}；不累加计数、不合并分位数。\n")
    output.write("> 口径：" + ("明确完整执行" if report.population == "completed" else "全部调度（可能含每日跳过，不代表完整执行）") + "；不是整套任务完整轮耗时。\n")
    if report.excluded:
        output.write("> 以下聚合组未进入完整执行耗时；仅有 avg/p50/p95 无法还原分类，未分类不代表跳过。\n")
        output.write("| 任务 | 版本 | 执行类别 | 样本数 |\n|---|---|---|---:|\n")
        for row in report.excluded:
            output.write(f"| {row['task']} | {row['version']} | {row['execution_class']} | {row['count']} |\n")
        output.write("> 范围：输入中匹配任务的全部版本，不受 --last 限制；各组计数不可跨组相加去重。\n")


def write_markdown(report: SpeedReport, output) -> None:
    _write_population(report, output)
    headers = ["任务", *report.versions]
    output.write("| " + " | ".join(headers) + " |\n")
    output.write("|" + "---|" * len(headers) + "\n")
    for task in report.tasks:
        cells = [_cell_text(report.cell(task, v), report.min_count) for v in report.versions]
        output.write("| " + " | ".join([task, *cells]) + " |\n")
    filled, total = _coverage(report)
    output.write(f"\n> 样本密度：{filled}/{total} 个格子达到 n≥{report.min_count}\n")

    if report.compares:
        output.write(
            "\n### 重构前后对比（p50 比值；阈值 x{:.2f}；两侧都要 n≥{} 才给方向）\n\n".format(
                report.noise_factor, report.compare_min_count
            )
        )
        output.write("| 任务 | 基线 | 新版 | 基线 p50 | 新版 p50 | 比值 | 判定 |\n")
        output.write("|---|---|---|---:|---:|---:|---|\n")
        for c in report.compares:
            output.write(
                f"| {c.task} | {c.base_version} | {c.new_version} | {format_ms(c.base_p50)} "
                f"| {format_ms(c.new_p50)} | {c.ratio:.2f}x | {_verdict_cell(c)} |\n"
            )


def write_json(report: SpeedReport, output) -> None:
    import json

    json.dump(
        {
            "population": report.population,
            "duplicate_rows_removed": report.duplicate_rows_removed,
            "release_axis": [
                {"version": version, "release": report.release_of(version)}
                for version in report.versions
            ],
            "excluded_groups": list(report.excluded),
            "excluded_scope": "输入中匹配任务的全部版本（不受 --last 限制）；计数仅为各聚合组原值，不可跨组相加去重",
            "versions": list(report.versions),
            "tasks": list(report.tasks),
            "min_count": report.min_count,
            "noise_factor": report.noise_factor,
            "cells": [
                {
                    "task": (task, version)[0],
                    "version": (task, version)[1],
                    "p50": cell.p50,
                    "p95": cell.p95,
                    "avg": cell.avg,
                    "count": cell.count,
                    "execution_class": cell.execution_class,
                    "release": cell.release,
                    "enough_samples": report.enough(cell),
                }
                for (task, version), cell in report.cells.items()
            ],
            "compares": [c.__dict__ | {"verdict_label": c.verdict_label} for c in report.compares],
        },
        output,
        ensure_ascii=False,
        indent=2,
    )


def _ai_seconds(value_ms: float) -> str:
    """AI 文本统一用秒，保留三位有效数字。"""
    return f"{value_ms / 1000:.3g}s"


def ai_summary(report: SpeedReport) -> str:
    """精简摘要：只放口径、版本范围、任务索引与限制，供 AI 先定位再读块。"""
    population = "明确完整执行" if report.population == "completed" else "全部调度（可能含每日跳过，不代表完整执行）"
    filled, total = _coverage(report)
    lines = [
        "速度报告摘要（AI 用）",
        f"口径：{population}",
        f"去重：核验重复返回行 {report.duplicate_rows_removed} 行；不累加计数、不合并分位数",
        f"范围：{len(report.versions)} 个版本 × {len(report.tasks)} 个任务；样本密度 {filled}/{total} 个格子达到 n≥{report.min_count}",
        "单位：耗时均为秒（p50 中位数）；n= 为样本数",
        "分块：versions.txt（版本轴）；tasks/（每任务一块）；chart-data.csv（折线图数据）；compares.txt（有对比时）",
        "限制：各任务 p50 不能相加当作整套任务完整轮耗时；未分类样本不代表每日跳过。",
    ]
    if report.skipped_versions:
        lines.append("无法解析版本号：" + "、".join(report.skipped_versions))
    lines.append("")
    lines.append("任务块索引：")
    for index, task in enumerate(report.tasks, 1):
        points = [report.cell(task, version) for version in report.versions]
        enough = sum(1 for cell in points if cell is not None and cell.count >= report.min_count)
        lines.append(f"tasks/{index:02d}_{_safe_name(task)}.txt = {task}（达标 {enough} 点）")
    return "\n".join(lines) + "\n"


def ai_versions(report: SpeedReport) -> str:
    """版本轴块：R 编号到完整 Release，避免短标签碰撞。"""
    lines = ["版本轴（横轴编号 → 完整 Release）"]
    for index, version in enumerate(report.versions, 1):
        cell = next((c for c in report.cells.values() if c.version == version), None)
        release = cell.release if cell is not None else version
        lines.append(f"R{index:02d} = {release}")
    return "\n".join(lines) + "\n"


def ai_task_block(report: SpeedReport, task: str) -> str:
    """单个任务的精简序列块；只保留实际存在的版本点。"""
    points: list[str] = []
    for index, version in enumerate(report.versions, 1):
        cell = report.cell(task, version)
        if cell is None:
            continue
        label = f"R{index:02d}"
        if cell.count < report.min_count:
            points.append(f"{label}=n={cell.count}")
        else:
            points.append(f"{label}={_ai_seconds(cell.p50)}(n={cell.count})")
    population = "明确完整执行" if report.population == "completed" else "全部调度（可能含每日跳过）"
    return f"任务：{task}\n口径：{population}\n序列：" + "、".join(points) + "\n"


def ai_compares(report: SpeedReport) -> str:
    """对比块；样本不足的判定原文保留。"""
    lines = [f"对比（p50 比值；两侧都达到 n≥{report.compare_min_count} 才判方向）"]
    for item in report.compares:
        lines.append(
            f"- {item.task}: {_ai_seconds(item.base_p50)} → {_ai_seconds(item.new_p50)}"
            f"，{item.ratio:.2f}x，{_verdict_cell(item)}"
            f"（n={item.base_count}/{item.new_count}）"
        )
    return "\n".join(lines) + "\n"


def _chart_task_order(report: SpeedReport, min_panels: int = 2) -> list[str]:
    """与 ``speed_charts._select_tasks`` 相同的选任务口径：至少 min_panels 个达标点。"""
    scored: list[tuple[str, int]] = []
    for task in report.tasks:
        enough = sum(
            1 for version in report.versions
            if (cell := report.cell(task, version)) is not None and cell.count >= report.min_count
        )
        if enough >= min_panels:
            scored.append((task, enough))
    return [task for task, _enough in sorted(scored, key=lambda item: -item[1])]


def ai_chart_data(report: SpeedReport) -> str:
    """折线图数据：与图片实际绘制的任务一致，CSV 便于 AI 或程序读取。

    列为 task, axis, release, p50_seconds, count, plotted。plotted=0 的点因样本不足
    没有画在图上；保留它说明缺口的真实原因。
    """
    lines = ["task,axis,release,p50_seconds,count,plotted"]
    for task in _chart_task_order(report):
        for index, version in enumerate(report.versions, 1):
            cell = report.cell(task, version)
            if cell is None:
                continue
            plotted = 1 if cell.count >= report.min_count else 0
            lines.append(
                f"{task},R{index:02d},{cell.release},{cell.p50 / 1000:.6g},{cell.count},{plotted}"
            )
    return "\n".join(lines) + "\n"


def _safe_name(task: str) -> str:
    """任务名作为文件名时只保留文字、数字、汉字与连字符。"""
    import re

    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", task, flags=re.UNICODE).strip("_")
    return cleaned or "task"


def write_ai_blocks(report: SpeedReport, out_dir: str | Path) -> Path:
    """把 AI 文本按块写入目录；返回目录路径。"""
    directory = Path(out_dir)
    tasks_dir = directory / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    (directory / "summary.txt").write_text(ai_summary(report), encoding="utf-8")
    (directory / "versions.txt").write_text(ai_versions(report), encoding="utf-8")
    (directory / "chart-data.csv").write_text(ai_chart_data(report), encoding="utf-8")
    for index, task in enumerate(report.tasks, 1):
        path = tasks_dir / f"{index:02d}_{_safe_name(task)}.txt"
        path.write_text(ai_task_block(report, task), encoding="utf-8")
    if report.compares:
        (directory / "compares.txt").write_text(ai_compares(report), encoding="utf-8")
    return directory


# ---------------------------------------------------------------- CLI


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog or "python -m tools.sentry.cli speed",
        description=module_summary(__doc__),
    )
    parser.add_argument("--input", help="fetch 落盘的速度聚合工件（.json）；不给则读 stdin")
    parser.add_argument("--population", choices=("completed", "all"), default="completed",
                        help="默认仅明确完整执行；all 查看原始调度耗时，未分类数据不判性能改善")
    parser.add_argument(
        "--last", type=int, default=DEFAULT_LAST,
        help=f"只看最近 N 个版本（默认 {DEFAULT_LAST}；0 = 全部）",
    )
    parser.add_argument(
        "--min-count", type=int, default=DEFAULT_MIN_COUNT,
        help=f"样本量门槛：count 低于它的版本显示 n=N 而不是耗时（默认 {DEFAULT_MIN_COUNT}）",
    )
    parser.add_argument(
        "--noise-factor", type=float, default=DEFAULT_NOISE_FACTOR,
        help=f"重构对比的噪声阈值：比值落在 [1/f, f] 内算噪声（默认 {DEFAULT_NOISE_FACTOR}）",
    )
    parser.add_argument("--task", help="只看这些任务，逗号分隔（默认全部）")
    parser.add_argument(
        "--compare", metavar="A..B",
        help="对比两个版本的耗时，输出比值与判定（改善/变慢/噪声内/证据不足），例如 v1.0.0-beta.46..v1.0.0-beta.49",
    )
    parser.add_argument(
        "--compare-min-count", type=int, default=DEFAULT_COMPARE_MIN_COUNT,
        help=f"对比判定要求两侧各自的最低样本量（默认 {DEFAULT_COMPARE_MIN_COUNT}；不足给「证据不足」）",
    )
    parser.add_argument("--format", choices=("console", "markdown", "json", "ai"), default="console",
                        help="ai = 打印精简摘要；详细序列用 --out-dir 分块写入目录")
    parser.add_argument("--out-dir", metavar="DIR",
                        help="把 AI 文本分块写入 DIR：summary.txt / versions.txt / tasks/ / compares.txt")
    parser.add_argument(
        "--chart", metavar="PATH",
        help="同时画 small multiples 图（每任务一格）到 PATH；需要 Pillow",
    )
    return parser


def collect_report(arguments: argparse.Namespace) -> SpeedReport:
    if arguments.input:
        artifact = load_artifact(arguments.input)
        if MEASUREMENT_SPEED not in artifact.measurements:
            available = "、".join(sorted(artifact.measurements)) or "（空）"
            raise ValueError(
                f"工件里没有 measurement '{MEASUREMENT_SPEED}'（speed 需要 span.description / release / "
                f"count_unique(trace) / p50|p95|avg(span.duration) 的聚合行）。现有: {available}"
            )
        rows = artifact.get(MEASUREMENT_SPEED)
    else:
        import json

        rows = json.load(sys.stdin)
        if isinstance(rows, dict):
            rows = rows.get("rows", [])

    return build_speed_report(
        rows,
        last=arguments.last,
        min_count=arguments.min_count,
        noise_factor=arguments.noise_factor,
        compare_min_count=arguments.compare_min_count,
        task_filter=arguments.task,
        compare=arguments.compare,
        population=arguments.population,
    )


def main(argv: Sequence[str] | None = None, prog: str | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # reconfigure() 定义在 io.TextIOWrapper 上，而 sys.stdout 的静态类型是 typing.TextIO，
        # 直接调用会被类型检查报 reportAttributeAccessIssue；isinstance 收窄后静态与运行时都成立。
        # 这是 tools/sentry 各入口的统一写法，不要改回 hasattr。
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")

    arguments = create_argument_parser(prog).parse_args(argv)
    report = collect_report(arguments)

    writers = {"console": write_console, "markdown": write_markdown, "json": write_json,
               "ai": lambda report, output: output.write(ai_summary(report))}
    writers[arguments.format](report, sys.stdout)

    block_dir = arguments.out_dir
    if arguments.format == "ai" and not block_dir:
        stem = Path(arguments.input).stem if arguments.input else "report"
        block_dir = str(Path("temp/speed") / f"{stem}.ai")
    if arguments.chart:
        # 延迟导入：绘图需要 Pillow，发布包解释器没有它；不画图的路径不受影响。
        try:
            from .speed_charts import write_chart
        except ImportError:
            from lib.speed_charts import write_chart
        write_chart(report, arguments.chart)
        print(f"\n图: {arguments.chart}", file=sys.stderr)
        if not block_dir:
            block_dir = str(Path(arguments.chart).with_suffix(".ai"))
    if block_dir:
        written = write_ai_blocks(report, block_dir)
        print(f"AI 分块: {written}（{len(report.tasks)} 个任务块）", file=sys.stderr)

    return 0
