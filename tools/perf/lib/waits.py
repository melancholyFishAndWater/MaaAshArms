#!/usr/bin/env python3
"""从真实 `maafw.log` 审计等待：`wait_freezes` 的推荐 `time` 与显式 `delay` 的取舍。

    python tools/perf/cli.py waits                              # 默认扫本地 release 与 AUTO-MAS 托管目录
    python tools/perf/cli.py waits TaskEntrust                   # 只看一个节点
    python tools/perf/cli.py waits escort.json                   # 只看这个 pipeline 文件的节点
    python tools/perf/cli.py waits --logs debug/maafw.log --json temp/perf/waits.json
    python tools/perf/cli.py waits BaseProbeBlackPage --phase post --min-samples 1
    python tools/perf/cli.py waits --selftest

数据源是 `Node.WaitFreezes.*` 事件、同一窗口内的 `TemplateComparator::analyze` 逐帧 score、
`TaskBase::sleep` 的实际睡眠，以及 `next` 候选的首次命中；配置形态读当前
`assets/resource/pipeline/**/*.json`。所有非 `keep` 结论都标 `needs_ab`：日志不能证明更短的
等待或 delay 安全，工具只给建议，不改 pipeline。

实现分在 `tools/perf/lib/waits_lib/` 七个模块（consts / logs / config / stats / report /
cli / selftest）；本文件只做仓库根引导并调用 `main()`。口径与参数见
`tools/perf/docs/waits.md`。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.perf.lib.waits_lib.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
