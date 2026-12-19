"""保留策略的默认值，以及可选的 `tools/cleanup/config.json` 覆盖。

默认忽略项挑的是"删了要重新下载/重登"的目录；也可在清理根部的 `.cleanupignore` 里
按名称或相对路径 glob 追加文件/目录模式（格式见 `README.md`）：

- `flow`：流程图产物（重画要跑一遍证据包）；
- `M9A`：参考仓库副本；
- `telemetry`：遥测工件缓存（`temp/telemetry/`，重新落盘要联网）；
- `sentry-cfg`：Sentry CLI 凭据副本（删了要重新 `sentry auth login` 并复制 `cli.db`）；
- `uvcache` / `uvtools`：`uvx` 的包缓存，重建慢。
"""

from __future__ import annotations

import json
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = TOOL_ROOT / "config.json"

DEFAULT_DAYS = 7
DEFAULT_IGNORE_FILE = ".cleanupignore"
DEFAULT_IGNORE = [
    "flow",
    "M9A",
    "MaaFramework",
    "telemetry",
    "sentry-cfg",
    "uvcache",
    "uvtools",
]


def load_ignore_file(path: Path | str) -> list[str]:
    """读取 `.cleanupignore` 风格的忽略文件：一行一个模式，空行与 `#` 开头的行忽略。

    文件不存在或读不出时返回空列表；调用方显式给的路径由调用方先做存在性校验。
    模式本身不在这里解释（文件/目录、glob、`**` 的匹配见 `temp_clean`）。
    """
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    patterns: list[str] = []
    for line in text.splitlines():
        item = line.strip()
        if item and not item.startswith("#"):
            patterns.append(item)
    return patterns


def load_config() -> tuple[int, list[str]]:
    """返回 `(days, ignore)`；没有配置文件就用默认值。坏文件按默认值处理（不中断清理）。"""
    if not CONFIG_PATH.is_file():
        return DEFAULT_DAYS, list(DEFAULT_IGNORE)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_DAYS, list(DEFAULT_IGNORE)
    if not isinstance(data, dict):
        return DEFAULT_DAYS, list(DEFAULT_IGNORE)
    days = data.get("days", DEFAULT_DAYS)
    ignore = data.get("ignore", DEFAULT_IGNORE)
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        days = DEFAULT_DAYS
    if not isinstance(ignore, list) or not all(isinstance(i, str) for i in ignore):
        ignore = DEFAULT_IGNORE
    return days, list(ignore)
