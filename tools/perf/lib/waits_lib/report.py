"""waits 的三种输出：终端摘要、Markdown 报告、JSON / CSV。

报告只陈述日志里能读到的事实与据此给出的建议；`needs_ab` 的条目必须真机 A/B 才能上线。
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict
from datetime import datetime
from typing import Any

from .config import NodeSetting, WaitSetting
from .consts import ALGO_VERSION, SCHEMA_VERSION
from .stats import Analysis, Item, Metrics

VERDICT_LABEL = {
    "keep": "保持",
    "lower": "降低",
    "raise": "提高",
    "remove": "删除",
    "fix_target": "改 target",
    "drop_delay": "删 delay",
    "insufficient": "样本不足",
}

CONFIDENCE_LABEL = {
    "high": "高",
    "medium": "中",
    "low": "低",
    "none": "—",
}


def format_ms(value: float | int | None) -> str:
    if value is None:
        return "—"
    if value >= 1000:
        return f"{value / 1000:.1f} s"
    return f"{int(value)} ms"


def _wait_payload(wait: WaitSetting | None) -> dict[str, Any] | None:
    if wait is None:
        return None
    return {
        "time_ms": wait.time_ms,
        "rate_limit_ms": wait.rate_limit_ms,
        "threshold": wait.threshold,
        "timeout_ms": wait.timeout_ms,
        "form": wait.form,
        "target": wait.target,
        "target_offset": wait.target_offset,
    }


def _config_payload(config: NodeSetting | None) -> dict[str, Any] | None:
    if config is None:
        return None
    return {
        "file": config.file,
        "line": config.line,
        "action": config.action,
        "recognition": config.recognition,
        "next": config.next,
        "pre_delay": config.pre_delay,
        "post_delay": config.post_delay,
        "repeat_delay": config.repeat_delay,
        "repeat": config.repeat,
        "explicit": list(config.explicit),
        "pre_wait": _wait_payload(config.pre_wait),
        "post_wait": _wait_payload(config.post_wait),
        "repeat_wait": _wait_payload(config.repeat_wait),
    }


def _advice(item: Item) -> str:
    if item.verdict in ("lower", "raise") and item.time_lo_ms is not None:
        if item.time_lo_ms == item.time_hi_ms:
            return f"time={item.time_lo_ms}"
        return f"time={item.time_lo_ms}-{item.time_hi_ms}"
    if item.verdict == "drop_delay":
        if item.time_lo_ms is not None and item.time_lo_ms == item.time_hi_ms:
            return f"time={item.time_lo_ms} / delay={item.delay_ms}"
        if item.delay_ms is not None:
            return f"delay={item.delay_ms}"
        return "删 delay"
    if item.kind == "delay":
        if item.delay_ms is not None:
            return f"delay={item.delay_ms}"
        return "保持"
    if item.verdict in ("remove", "fix_target", "insufficient"):
        return VERDICT_LABEL[item.verdict]
    return "保持"


def _item_payload(item: Item) -> dict[str, Any]:
    return {
        "node": item.node,
        "kind": item.kind,
        "phase": item.phase,
        "time_ms": item.time_ms,
        "form": item.form,
        "rate_limit_ms": item.rate_limit_ms,
        "timeout_ms": item.timeout_ms,
        "threshold": item.threshold,
        "config": _config_payload(item.config),
        "config_mismatch": item.config_mismatch,
        "confidence": item.confidence,
        "recommendation": {
            "verdict": item.verdict,
            "needs_ab": item.needs_ab,
            "time_lo_ms": item.time_lo_ms,
            "time_hi_ms": item.time_hi_ms,
            "rate_limit_hint_ms": item.rate_limit_hint_ms,
            "delay_ms": item.delay_ms,
            "saving_ms": item.saving_ms,
            "reasons": item.reasons,
        },
        "metrics": asdict(item.metrics),
        "evidence": item.evidence,
    }


def build_payload(analysis: Analysis, sources: list[str], rev_known: bool) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "algo_version": ALGO_VERSION,
        "tool": "tools/perf/lib/waits.py",
        "generated_at": datetime.now().isoformat(sep=" ", timespec="seconds"),
        "sources": sources,
        "rev_known": rev_known,
        "files": [
            {
                "path": str(info.path),
                "rev": info.rev,
                "size": info.scan.size,
                "lines": info.scan.lines,
                "matched": info.scan.matched,
                "span": (
                    [
                        info.scan.first_ts.isoformat(sep=" ", timespec="milliseconds"),
                        info.scan.last_ts.isoformat(sep=" ", timespec="milliseconds"),
                    ]
                    if info.scan.first_ts is not None and info.scan.last_ts is not None
                    else None
                ),
                "windows": len(info.scan.windows),
                "ok": info.scan.ok_windows,
                "fail": len(info.scan.windows) - info.scan.ok_windows,
                "samples": info.scan.samples,
                "skipped": info.scan.skipped,
                "malformed": info.scan.malformed,
                "context_events": info.scan.context_events,
                "orphan_events": info.scan.orphan_events,
                "unclosed": info.scan.unclosed,
                "duplicate_events": info.scan.duplicate_events,
                "stray_samples": info.scan.stray_samples,
                "unattributed_sleeps": info.scan.unattributed_sleeps,
                "unattributed_ms": info.scan.unattributed_ms,
            }
            for info in analysis.files
        ],
        "summary": {
            "windows": analysis.windows,
            "ok": analysis.ok,
            "fail": analysis.fail,
            "samples": analysis.samples,
            "items": len(analysis.items),
            "insufficient": analysis.insufficient,
            "potential_saving_ms": analysis.saving_ms,
            "pipeline_files": analysis.pipeline_files,
            "pipeline_nodes": analysis.pipeline_nodes,
        },
        "nodes": [_item_payload(item) for item in sorted(analysis.items, key=_sort_key)],
        "warnings": analysis.warnings,
    }


def _sort_key(item: Item) -> tuple[int, str, str]:
    return (-item.saving_ms, item.node, item.phase)


def render_text(analysis: Analysis) -> None:
    files = analysis.files
    if files:
        first = files[0].scan.first_ts
        last = files[-1].scan.last_ts
        span = (
            f"{first.isoformat(sep=' ', timespec='seconds')} → "
            f"{last.isoformat(sep=' ', timespec='seconds')}"
            if first is not None and last is not None
            else "读不出时间跨度"
        )
    else:
        span = "—"
    print(
        f"waits：{len(files)} 份日志 / {analysis.windows} 个窗口"
        f"（成功 {analysis.ok}，失败 {analysis.fail}）/ {analysis.samples} 次逐帧采样"
    )
    print(f"       {span}")
    print(
        f"       当前 pipeline：{analysis.pipeline_files} 个文件 / "
        f"{analysis.pipeline_nodes} 个节点"
    )

    ordered = sorted(analysis.items, key=_sort_key)
    if ordered:
        print("")
        print("建议（按预估节省排序）：")
        header = (
            f"  {'节点':<30} {'相位':<11} {'当前':>8} {'建议':>15} "
            f"{'结论':<9} {'置信':<4} {'A/B':<3} 理由"
        )
        print(header)
        for item in ordered:
            current = (
                f"time={item.time_ms}"
                if item.kind == "wait"
                else f"delay={item.time_ms}"
            )
            print(
                f"  {item.node:<30} {item.phase:<11} {current:>8} "
                f"{_advice(item):>15} {VERDICT_LABEL.get(item.verdict, item.verdict):<9} "
                f"{CONFIDENCE_LABEL.get(item.confidence, item.confidence):<4} "
                f"{'是' if item.needs_ab else '—':<3} "
                f"{'；'.join(item.reasons)}"
            )
        print("")
        print(f"预估节省（含 delay）：{format_ms(analysis.saving_ms)}")
        if analysis.insufficient:
            print(f"样本不足 / 无逐帧证据：{analysis.insufficient} 项（见 JSON 或 --md）")
    else:
        print("")
        print("没有匹配的等待或显式 delay。")

    if analysis.warnings:
        print("")
        print("警告：")
        for warning in analysis.warnings:
            print(f"  - {warning}")


def render_markdown(analysis: Analysis) -> str:
    ordered = sorted(analysis.items, key=_sort_key)
    lines: list[str] = [
        "# 等待审计（waits）",
        "",
        "> 只读分析：数字来自 `maafw.log` 里的 `Node.WaitFreezes.*` 与逐帧 score。",
        "> 标了 `needs_ab` 的建议只表示「日志支持这样改」，不证明改完下一步仍命中；上线前必须真机 A/B。",
        "",
        "## 1. 概览",
        "",
        f"- 日志：{len(analysis.files)} 份",
        f"- 窗口：{analysis.windows}（成功 {analysis.ok}，失败 {analysis.fail}）",
        f"- 逐帧采样：{analysis.samples}",
        f"- 当前 pipeline：{analysis.pipeline_files} 个文件 / {analysis.pipeline_nodes} 个节点",
        f"- 预估节省：{format_ms(analysis.saving_ms)}",
        f"- 样本不足：{analysis.insufficient} 项",
        "",
    ]
    for info in analysis.files:
        span = (
            f"{info.scan.first_ts.isoformat(sep=' ', timespec='seconds')} → "
            f"{info.scan.last_ts.isoformat(sep=' ', timespec='seconds')}"
            if info.scan.first_ts is not None and info.scan.last_ts is not None
            else "—"
        )
        lines.append(
            f"- `{info.path}`：{span}；修订 `{info.rev or '—'}`；"
            f"窗口 {len(info.scan.windows)}（成功 {info.scan.ok_windows}）/ "
            f"采样 {info.scan.samples}"
        )
    lines.append("")

    lines += [
        "## 2. 推荐",
        "",
        "| 节点 | 相位 | 当前 | 建议 | 结论 | 置信度 | A/B | 理由 |",
        "| --- | --- | ---: | --- | --- | --- | --- | --- |",
    ]
    for item in ordered:
        current = f"time={item.time_ms}" if item.kind == "wait" else f"delay={item.time_ms}"
        lines.append(
            f"| `{item.node}` | {item.phase} | {current} | {_advice(item)} | "
            f"{VERDICT_LABEL.get(item.verdict, item.verdict)} | "
            f"{CONFIDENCE_LABEL.get(item.confidence, item.confidence)} | "
            f"{'是' if item.needs_ab else '—'} | {'；'.join(item.reasons)} |"
        )
    lines.append("")

    lines += ["## 3. 节点明细", ""]
    for item in sorted(analysis.items, key=lambda entry: (entry.node, entry.phase)):
        lines.append(f"### `{item.node}` · {item.phase}")
        lines.append("")
        lines.append(f"- 结论：**{VERDICT_LABEL.get(item.verdict, item.verdict)}**"
                     f"（置信度 {CONFIDENCE_LABEL.get(item.confidence, item.confidence)}，"
                     f"A/B：{'需要' if item.needs_ab else '不需要'}）")
        if item.kind == "wait":
            metrics = item.metrics
            lines.append(
                f"- 窗口 {metrics.windows}（成功 {metrics.ok} / 失败 {metrics.fail}）、"
                f"采样 {metrics.samples}、变化采样占比 {metrics.change_rate:.0%}"
            )
            lines.append(
                f"- elapsed p50/p90：{format_ms(metrics.elapsed_p50_ms)} / "
                f"{format_ms(metrics.elapsed_p90_ms)}；"
                f"稳定间隔 settle p50/p90：{format_ms(metrics.settle_p50_ms)} / "
                f"{format_ms(metrics.settle_p90_ms)}（n={metrics.settle_n}）"
            )
            if metrics.target_windows:
                lines.append(
                    f"- 下一步目标：{metrics.target_windows} 个窗口有候选信息，"
                    f"其中 {metrics.target_fail_windows} 个命中前有失败；"
                    f"命中延迟 p50 {format_ms(metrics.target_hit_p50_ms)}"
                )
        else:
            metrics = item.metrics
            lines.append(
                f"- 睡眠样本 {metrics.sleeps}、p50/p90 "
                f"{format_ms(metrics.sleep_p50_ms)} / {format_ms(metrics.sleep_p90_ms)}、"
                f"合计 {format_ms(metrics.sleep_total_ms)}"
            )
        if item.config is not None:
            lines.append(
                f"- 当前配置：`{item.config.file}`:{item.config.line}"
                f"（action={item.config.action}，recognition={item.config.recognition}）"
            )
        else:
            lines.append("- 当前配置：节点不在当前 pipeline 里")
        if item.config_mismatch:
            lines.append("- **配置与日志不一致**（运行版本可能不同）")
        for reason in item.reasons:
            lines.append(f"- {reason}")
        lines.append("")

    lines += [
        "## 4. 证据",
        "",
        "| 节点 | 相位 | 位置 | task_id | wf_id | elapsed | settle | 采样 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in ordered:
        for evidence in item.evidence:
            location = f"`{evidence['file']}`:{evidence['line']}"
            lines.append(
                f"| `{item.node}` | {item.phase} | {location} | "
                f"{evidence.get('task_id', '—')} | {evidence.get('wf_id', '—')} | "
                f"{format_ms(evidence.get('elapsed'))} | "
                f"{format_ms(evidence.get('settle_ms'))} | "
                f"{evidence.get('samples', '—')} |"
            )
    lines.append("")

    lines += ["## 5. 异常与边界", ""]
    if analysis.warnings:
        for warning in analysis.warnings:
            lines.append(f"- {warning}")
    else:
        lines.append("- 无")
    lines += [
        "- 纯数字与 object 形态只能从当前 pipeline 判断，日志事件不带 `target` / `target_offset`。",
        "- `WaitFreezes.Failed` 是「未收敛 / 超时」，动作与任务继续，不等于节点失败。",
        "- 没有 `vision/` 时不判断「稳定但分数低」的具体原因（弹窗、遮挡、错误页）。",
        "",
    ]
    return "\n".join(lines)


CSV_COLUMNS = [
    "node",
    "kind",
    "phase",
    "time_ms",
    "form",
    "verdict",
    "confidence",
    "needs_ab",
    "time_lo_ms",
    "time_hi_ms",
    "rate_limit_hint_ms",
    "delay_ms",
    "saving_ms",
    "windows",
    "ok",
    "fail",
    "samples",
    "elapsed_p50_ms",
    "elapsed_p90_ms",
    "settle_p50_ms",
    "settle_p90_ms",
    "change_rate",
    "static_share",
    "low_score_share",
    "target_windows",
    "target_fail_windows",
    "sleeps",
    "sleep_p50_ms",
    "config_file",
    "config_line",
    "config_mismatch",
    "reasons",
]


def render_csv(analysis: Analysis) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for item in sorted(analysis.items, key=lambda entry: (entry.node, entry.phase)):
        metrics: Metrics = item.metrics
        writer.writerow(
            {
                "node": item.node,
                "kind": item.kind,
                "phase": item.phase,
                "time_ms": item.time_ms,
                "form": item.form,
                "verdict": item.verdict,
                "confidence": item.confidence,
                "needs_ab": int(item.needs_ab),
                "time_lo_ms": item.time_lo_ms if item.time_lo_ms is not None else "",
                "time_hi_ms": item.time_hi_ms if item.time_hi_ms is not None else "",
                "rate_limit_hint_ms": (
                    item.rate_limit_hint_ms if item.rate_limit_hint_ms is not None else ""
                ),
                "delay_ms": item.delay_ms if item.delay_ms is not None else "",
                "saving_ms": item.saving_ms,
                "windows": metrics.windows,
                "ok": metrics.ok,
                "fail": metrics.fail,
                "samples": metrics.samples,
                "elapsed_p50_ms": round(metrics.elapsed_p50_ms),
                "elapsed_p90_ms": round(metrics.elapsed_p90_ms),
                "settle_p50_ms": round(metrics.settle_p50_ms),
                "settle_p90_ms": round(metrics.settle_p90_ms),
                "change_rate": f"{metrics.change_rate:.4f}",
                "static_share": f"{metrics.static_share:.4f}",
                "low_score_share": f"{metrics.low_score_share:.4f}",
                "target_windows": metrics.target_windows,
                "target_fail_windows": metrics.target_fail_windows,
                "sleeps": metrics.sleeps,
                "sleep_p50_ms": round(metrics.sleep_p50_ms),
                "config_file": item.config.file if item.config is not None else "",
                "config_line": item.config.line if item.config is not None else "",
                "config_mismatch": int(item.config_mismatch),
                "reasons": " | ".join(item.reasons),
            }
        )
    return buffer.getvalue()


def write_json(path: str, payload: dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=4)
        handle.write("\n")
