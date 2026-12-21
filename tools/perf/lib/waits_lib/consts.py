"""waits 的常量与正则：日志行格式、默认日志位置、参数默认值、判定阈值、算法版本。

改这里等于改口径：`tools/perf/docs/waits.md` 的「默认值与判定阈值」必须同步。
默认值按 MaaFramework v5.15 的 `source/MaaFramework/Resource/PipelineTypes.h`：
`WaitFreezesParam{time=0, threshold=0.95, rate_limit=1000, timeout=20000}`、
`pre_delay` / `post_delay` = 200、`repeat_delay` = 0。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_VERSION = 1
ALGO_VERSION = "waits-1.0.0"

DEFAULT_LOG_GLOBS = (
    "D:/MaaAshArms/debug",
    "D:/AUTO-MAS/data/mfw/*/debug",
)
LOG_GLOB = "maafw*.log"
DEFAULT_PIPELINE_DIR = REPO_ROOT / "assets" / "resource" / "pipeline"
DEFAULT_MIN_SAMPLES = 3
EVIDENCE_LIMIT = 5

# MaaFW v5.15 默认值（PipelineTypes.h）。
DEFAULT_WAIT_TIME = 0
DEFAULT_RATE_LIMIT = 1000
DEFAULT_THRESHOLD = 0.95
DEFAULT_TIMEOUT = 20_000
DEFAULT_PRE_DELAY = 200
DEFAULT_POST_DELAY = 200
DEFAULT_REPEAT_DELAY = 0
DEFAULT_REPEAT = 1

WAIT_PHASES = ("pre", "post", "repeat")
DELAY_PHASES = ("pre_delay", "post_delay", "repeat_delay")
CONTEXT_PHASES = ("context",)
ALL_PHASES = WAIT_PHASES + DELAY_PHASES

# 「错误兜底」候选：`next` 里这些名字不算目标候选。
ERROR_NEXT_PREFIXES = ("BaseBranchError", "BaseErrorNext", "BaseTaskStopError")

# 判定阈值。
COARSE_MARGIN_MS = 300
LOW_SCORE_FLOOR = 0.5
LOW_SCORE_SHARE = 0.5
STATIC_SHARE = 0.9
LOWER_MARGIN_MS = 200
RAISE_MARGIN_MS = 200
REC_STEP_MS = 100
DELAY_DRIFT_MS = 500
TARGET_MAX_GAP_MS = 60_000

CONF_HIGH_WINDOWS = 10
CONF_HIGH_SAMPLES = 30
CONF_MEDIUM_WINDOWS = 5
CONF_MEDIUM_SAMPLES = 5

LINE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]"
    r"\[([A-Z]+)\]\[Px(\d+)\]\[Tx(\d+)\]\[([^\]]+)\](?:\[L\d+\])?\[([^\]]+)\](.*)$"
)
WAIT_FREEZES = re.compile(
    r"\[msg=Node\.WaitFreezes\.(Starting|Succeeded|Failed)\] \[details=(\{.*\})\]\s*$"
)
ACTION = re.compile(
    r"\[msg=Node\.Action\.(Starting|Succeeded|Failed)\] \[details=(\{.*\})\]\s*$"
)
ACTION_NODE = re.compile(
    r"\[msg=Node\.ActionNode\.(Starting|Succeeded|Failed)\] \[details=(\{.*\})\]\s*$"
)
NEXT_LIST = re.compile(
    r"\[msg=Node\.NextList\.(Starting|Succeeded|Failed)\] \[details=(\{.*\})\]\s*$"
)
RECOGNITION = re.compile(
    r"\[msg=Node\.Recognition\.(Starting|Succeeded|Failed)\] \[details=(\{.*\})\]\s*$"
)
PIPELINE_NODE = re.compile(
    r"\[msg=Node\.PipelineNode\.(Starting|Succeeded|Failed)\] \[details=(\{.*\})\]\s*$"
)
SLEEP = re.compile(r"^(\d+)ms\s*$")
NODE_DONE = re.compile(r"PipelineTask node done \[result=(\{.*\})\] \[task_id_=(\d+)\]")
COMPARATOR = re.compile(
    r"^(?P<draw>\S+) "
    r"\[all_results_=(?P<all>\[.*?\])\] "
    r"\[filtered_results_=(?P<filtered>\[.*?\])\] "
    r"\[best_result_=(?P<best>null|\{.*?\})\] "
    r"\[cost=\d+ms\]"
)
WAIT_DRAW_SUFFIX = "_wait_freezes"
