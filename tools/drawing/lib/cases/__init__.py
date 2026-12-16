"""`flow_cases` 的实现：证据包编排（找证据、跑批量、记 manifest、保证幂等）。

入口仍是 `tools/drawing/lib/flow_cases.py`（命令行与口径见 `tools/drawing/README.md`）；
这里按职责拆成 pack / output / runner / evidence / overview / version_filter / cli，避免单文件过长。

对外沿用拆分前 `flow_cases` 模块顶层的全部名字（`tools/sentry/` 有从原路径
`from tools.drawing.lib.flow_cases import <名字>` 的调用，一个都不能少）。
"""

from __future__ import annotations

from .pack import (
    REPO_ROOT,
    LOG_NAMES,
    ROTATED_LOG_RE,
    PART_RE,
    RELEASE_VERSION_RE,
    EVIDENCE_ROOT,
    resource_version_from_release,
    _version_from_evidence,
    _WARNED_LOG_DIRS,
    _warn_extra_logs,
    _pick_log,
    Case,
    _LazyMember,
    _read_log_from_zips,
    load_case,
    discover_cases,
    log_digest,
    ISSUE_RE,
    TASK_ENTRY_RE,
    issue_name_of,
    task_name_of,
    log_stamp,
    _fmt_local,
    _telemetry_module,
    _pack_version,
)

from .output import (
    BULK_STEM_SUFFIXES,
    MANIFEST_NAME,
    STALE_SUFFIX,
    _safe_part,
    artifact_issue,
    base_filename,
    out_filename,
    rename_artifact,
    stale_name,
    load_manifest,
    save_manifest,
    clear_artifacts,
    prune_artifacts,
    _stale_record,
)

from .release_mark import (
    RELEASE_MARK,
    fixed_issue_ids,
    mark_suffix,
    set_enabled as set_release_mark,
    unmarked_name,
)

from .runner import (
    run_case,
)

from .signature import (
    code_stages,
    module_digest,
    parse_signature,
    raster_signature,
    repo_state,
)

from .evidence import (
    _EVIDENCE_DIRS,
    _evidence_on_error,
    _evidence_scene,
    _usable_evidence_case,
    set_evidence_dirs,
    _candidates_in,
    _zips_in,
    _evidence_candidates,
    _evidence_case,
    _has_evidence,
    _evidence_task_id,
    _evidence_event_note,
    _terminal_dispatcher,
    _fetch_evidence,
)

from .scene import (
    PACK_MARK,
    SCENE_DIR,
    export_local_scene,
    export_scene,
    local_scene_filename,
    prune_scene,
    scene_clock,
    scene_dir,
    scene_entries,
    scene_filename,
    select_scene,
)

from .overview import (
    overview_filename,
    run_overview,
)

from .cli import (
    _with_telemetry,
    create_argument_parser,
    main,
)

__all__ = [
    "Case",
    "EVIDENCE_ROOT",
    "ISSUE_RE",
    "LOG_NAMES",
    "MANIFEST_NAME",
    "PACK_MARK",
    "PART_RE",
    "RELEASE_VERSION_RE",
    "REPO_ROOT",
    "ROTATED_LOG_RE",
    "SCENE_DIR",
    "TASK_ENTRY_RE",
    "_EVIDENCE_DIRS",
    "_LazyMember",
    "_WARNED_LOG_DIRS",
    "_candidates_in",
    "_evidence_candidates",
    "_evidence_case",
    "_evidence_event_note",
    "_evidence_on_error",
    "_evidence_scene",
    "_evidence_task_id",
    "_fetch_evidence",
    "_fmt_local",
    "_has_evidence",
    "_pick_log",
    "_pack_version",
    "_read_log_from_zips",
    "_safe_part",
    "_stale_record",
    "_telemetry_module",
    "_terminal_dispatcher",
    "_usable_evidence_case",
    "_version_from_evidence",
    "_warn_extra_logs",
    "_with_telemetry",
    "_zips_in",
    "base_filename",
    "BULK_STEM_SUFFIXES",
    "STALE_SUFFIX",
    "RELEASE_MARK",
    "artifact_issue",
    "fixed_issue_ids",
    "mark_suffix",
    "rename_artifact",
    "set_release_mark",
    "unmarked_name",
    "code_stages",
    "module_digest",
    "parse_signature",
    "prune_artifacts",
    "raster_signature",
    "repo_state",
    "create_argument_parser",
    "discover_cases",
    "export_local_scene",
    "export_scene",
    "issue_name_of",
    "load_case",
    "load_manifest",
    "clear_artifacts",
    "local_scene_filename",
    "log_digest",
    "log_stamp",
    "main",
    "out_filename",
    "overview_filename",
    "prune_scene",
    "resource_version_from_release",
    "run_case",
    "run_overview",
    "save_manifest",
    "scene_clock",
    "scene_dir",
    "scene_entries",
    "scene_filename",
    "select_scene",
    "set_evidence_dirs",
    "stale_name",
    "task_name_of",
]
