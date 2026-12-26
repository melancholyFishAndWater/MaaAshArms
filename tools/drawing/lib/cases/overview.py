"""概览卡：没有可画日志时的降级产物（问题号/标题/失败节点/次数/现场图/链接）。

只有 `run_overview` 与文件名分配；遥测卡字段来自 `tools.sentry.telemetry_index`。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any

from tools.drawing.lib.flow_from_log import (
    FlowResult,
    Note,
    render_overview,
)

from .evidence import _case_matches_card, _evidence_case, _evidence_on_error
from .output import _own_rest, _safe_part, artifact_issue, find_existing, rename_artifact
from .pack import _fmt_local, _telemetry_module
from .release_mark import mark_suffix
from .signature import code_stages
from ..flowlog.cache import lookup, restore
from ..flowlog.trace import notes_payload, stage_digest
from .tasker_observations import tasker_observations

log = logging.getLogger("tools.flow_cases")


class OverviewEnvironmentError(RuntimeError):
    """概览卡渲染环境不可用（例如缺 Pillow）；调用方应记为失败而不是“跳过”。"""


_CATEGORY_CONTROLLER = "设备异常"
_CATEGORY_TASKER = "疑似设备断连"
_CATEGORY_MISMATCH = "证据错配"


def _overview_category(card: Any, match: bool | None, tasker_notes: list[tuple[str, str]]) -> str:
    """返回有直接证据支持的概览分类；缺证据时不猜。"""
    if match is False:
        return _CATEGORY_MISMATCH
    if (
        str(getattr(card, "node_name", "") or "") == "controller_initialization_failed"
        and str(getattr(card, "stage", "") or "") == "controller"
    ):
        return _CATEGORY_CONTROLLER
    if match is True and any("Tasker not inited" in text for text, _kind in tasker_notes):
        return _CATEGORY_TASKER
    return ""


def overview_filename(
    short_id: str, outdir: str, manifest: dict, fingerprint: dict, label: str = "",
    category: str = "",
) -> str:
    """概览卡文件名：`<SHORT>[_<问题名>][_已修复待发版].png`；被**别的**产物占用时追加指纹短哈希。

    `label` 是遥测卡上的问题名（`Maa task failed: Reward` → `Reward`）：产物叫
    `PYTHON-3B_Reward.png`，读图的人不用回查标题。

    占用判据只看 `fingerprint["short_id"]`：概览卡的身份就是问题号，`last_seen` /
    `release` / 渲染器版本变了都不该换名字——否则库里每来一次新事件就多一个
    `<SHORT>_<哈希>.png`，与增量清理互相打架（这一轮写哈希名、下一轮又删掉写回原名）。
    同一个名字上是别的 issue、或是不带 `short_id` 的记录（单包流程图）时才算被占用。

    「已修复待发版」的后缀由 `cases/release_mark.py` 决定（提交里已 `Fixes`、还没发版）。
    """
    import hashlib
    import json

    safe = _safe_part(label) if label else ""
    safe_category = _safe_part(category) if category else ""
    stem = f"{short_id}_{safe}" if safe else short_id
    if safe_category:
        stem = f"{stem}_{safe_category}"
    base = f"{stem}{mark_suffix(short_id)}.png"

    def taken(name: str) -> bool:
        """这个名字被**别人**的产物占着吗？

        有记录时看它属于哪个 issue；没有记录、又是本工具给这个 issue 用的名字
        （`<SHORT>[_问题名].png` 这类形状）就当成自己的旧图，直接覆盖——否则记录一旦丢了
        （改名、旧版本留下的），旧卡会永远占着名字，新卡只能写哈希名（实测 PYTHON-V：
        旧卡 25 次/.65 一直躺在 temp/flow，新卡叫 PYTHON-V_2c6cb52faaaf.png）。
        别的无主文件才算占用。
        """
        record = manifest["cases"].get(name)
        if record is not None:
            return record.get("fingerprint", {}).get("short_id") != short_id
        issue, rest = artifact_issue(name)
        return not (issue and _own_rest(rest, label))

    if not taken(base):
        return base
    digest = hashlib.sha256(
        json.dumps(fingerprint, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    return f"{stem}_{digest}.png"


def run_overview(
    card: Any,
    *,
    outdir: str,
    mermaid: bool,
    force: bool,
    manifest: dict,
    no_log_hint: bool = True,
    origin: str = "case",
    kept: set[str] | None = None,
) -> FlowResult | None:
    """画一条遥测 issue 的概览卡（没有可画的完整日志时的降级产物）。

    `no_log_hint=True` 时在卡上补一句"怎么补完整输出"；证据包在但解析不出流程时传 False。
    卡片内容与绘制实现都没变时按轨迹跳过（`render_overview` 里判），产物名登记进 `kept`。
    """

    rel = card.release or ""
    evidence_case = _evidence_case(card.short_id) if origin == "bulk" else None
    match = (
        _case_matches_card(evidence_case, card) if evidence_case is not None else None
    )
    validated_case = evidence_case if match is True else None
    # 严格接口会再次按 issue 的标题与事件身份过滤，未知/错配时不贴现场图。
    images = _evidence_on_error(card.short_id, card)
    tasker_notes: list[tuple[str, str]] = []
    if validated_case is not None:
        tasker_notes = tasker_observations(validated_case, card)
    category = _overview_category(card, match, tasker_notes)
    fields = [
        ("问题号", card.short_id),
        ("标题", card.title or "—"),
        ("失败节点", f"{card.node_name}/{card.stage}" if card.node_name else "—"),
        ("任务入口", card.label or "—"),
        ("次数", str(card.count if card.count is not None else "—")),
        ("状态", card.status or "—"),
        ("最后出现", _fmt_local(card.last_seen)),
        ("首次收到", _fmt_local(card.received)),
        ("资源版本", rel or "—"),
        ("分类", category or "—"),
        ("链接", card.permalink or "—"),
    ]
    notes = [Note(text, kind) for text, kind in _telemetry_module().card_notes(card, [])]
    notes.extend(Note(text, kind) for text, kind in tasker_notes)
    if no_log_hint:
        notes.append(
            Note(
                f"无本地日志：批量默认会自动尝试拉取；也可手动跑 "
                f"`python -m tools.sentry.cli evidence {card.short_id}`（需联网）",
                "fail",
            )
        )
    fingerprint = {
        "short_id": card.short_id,
        "last_seen": card.last_seen,
        "release": rel,
        "images": len(images),
        "category": category,
    }
    name = overview_filename(
        card.short_id, outdir, manifest, fingerprint, label=card.label, category=category
    )
    target = os.path.join(outdir, name)
    old = None if force else find_existing(outdir, manifest, name, fingerprint)
    if old and mermaid and not os.path.isfile(os.path.join(outdir, os.path.splitext(old[0])[0] + '.mmd')):
        old = None
    title = f"遥测问题 {card.short_id}"
    subtitle = f"{card.count or 0} 次 · {card.status or '?'}"
    hit = None if force or old else lookup(outdir, 'card:' + stage_digest(fingerprint), mermaid)
    if hit:
        stages = hit[1]['record']['trace_stages']
        card_hash = stage_digest(dict(title=title, subtitle=subtitle, fields=fields,
                                      images=[os.path.basename(p) for p in images], notes=notes_payload(notes)))
        if stages.get('card') == card_hash and stages.get('raster_impl') == code_stages()['raster_impl']:
            old = (name, restore(hit, outdir, name, manifest, mermaid))
    if old is not None and old[0] != name:
        # 只有「已修复待发版」标记（或日志时间标签）那段变了：先把上一轮的卡改名、
        # 不重画，之后 `render_overview` 的"文件还在就跳过"才认得出来。
        rename_artifact(outdir, manifest, old[0], name)
        old = (name, manifest["cases"].get(name, old[1]))
    try:
        result = render_overview(
            target,
            title=title,
            subtitle=subtitle,
            fields=fields,
            images=images,
            notes=notes,
            mermaid=mermaid,
            trace_extra={"code": code_stages()},
            recorded_stages=(
                (old[1].get("trace_stages") if old else None) or None
            ),
        )
    except ModuleNotFoundError as exc:
        # 缺 Pillow 这类环境问题不是“跳过”：批量调用方必须计入 failed 并返回非 0。
        raise OverviewEnvironmentError(f"{card.short_id}: {exc}") from exc
    if result.skipped:
        log.info("跳过（%s）：%s", result.skip_reason, target)
        if kept is not None:
            kept.add(name)
        return None
    manifest["cases"][name] = {
        "fingerprint": fingerprint,
        # 清理旧产物靠这两个字段判断"这条记录属于哪个 issue、是批量还是单包画的"
        "issue": card.short_id,
        "origin": origin,
        # 增量判定：分步摘要与合成 sha（`flowlog/trace.py`）
        "trace": result.trace,
        "trace_stages": result.trace_stages,
        "path": result.path,
        "mermaid": result.mermaid,
        "width": result.width,
        "height": result.height,
        "steps": result.steps,
        "boxes": result.boxes,
        "rounds": result.rounds,
        "columns": result.columns,
        "overlay_groups": result.overlay_groups,
        "truncated_start": result.truncated_start,
        "derived_from": result.derived_from,
        "out_of_order": result.out_of_order,
        "notes": [n.text for n in result.notes],
        "rendered_at": datetime.now().isoformat(timespec="seconds"),
        "stale": None,
    }
    if kept is not None:
        kept.add(name)
    print(f"概览 {card.short_id} → {result.path}  ({result.width}×{result.height})")
    return result
