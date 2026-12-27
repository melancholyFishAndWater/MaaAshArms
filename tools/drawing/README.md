# tools/drawing —— 绘图工具

把**一次运行**的日志（外加可选的识别帧、失败现场图）还原成一张「横向 = 轮次、纵向 = 轮内顺序」的
PNG；也能把白板目录里的图片统一成 png 并改写引用。

只读本地证据：不联网、不驱动设备、不改日志与输入图片。产物默认落在**仓库根的 `temp/flow/`**。
使用默认产出目录（没给 `--out` / `--outdir`，或 `--outdir` 指向 `temp/flow`）时，`flow` / `cases` /
`latest` 画完后按**本轮对账、旧图缓存**清理目录：保留本轮输入、本轮产物（含按 `manifest.json`
复用/跳过的旧图、批量模式失败 issue 按现有规则保留的旧图）、`manifest.json`（`cases` / `latest`；
`flow` 不用 manifest）与这些产物对应的 `images/` 现场图。旧图、Mermaid 和现场图移入固定的
`temp/flow-cache/`，再次需要且轨迹一致时自动移回，不重新绘制。无需额外参数。
没被本轮用到的 `.log`、未知文件与子目录仍递归删除，
不跟随符号链接/目录联接，删不掉只警告、不阻断本次绘制。显式给 `--out` 或指向别处的 `--outdir`
时不清空；只读预览（`--list*` / `--telemetry-only`）与 `cases --no-prune` 也不清理；
`cases --clean-flow` 仍是显式整清绘图产物后再画。`cases` / `latest` 用默认目录时也靠
`manifest.json` 做增量（未变图跳过）。非批量模式本轮有绘制失败或没产出任何产物、批量模式
空库（`cards` 为空）时跳过对账；输入路径就是输出目录或包含它时整次跳过（避免删掉输入）。

入口只有一个：

```bash
python tools/drawing/cli.py <flow|cases|latest|whiteboard> [参数...]
```

| 子命令 | 干什么 | 典型输入 |
| --- | --- | --- |
| `flow` | 一段日志 → 一张图（每次运行单独画） | `maafw.log`、MFA 导出 zip 里的那份 |
| `cases` | 一个证据包 → 图，带 `manifest.json` 幂等；也能按遥测库批量出图 | `debug/` 目录、导出包（可多卷）、单份日志 |
| `latest` | 本地最近一次方案：最新失败 / 指定任务最近一次 / 最近一次任务链 | `debug/` 目录、安装根、`maafw*.log` |
| `whiteboard` | 白板图片统一成 png 并改写 `.canvas` / `.md` 里的引用 | `docs/白板/` |

本地日志检索见 [logs 用法](../logs/README.md)。drawing 消费日志规则并绘图，现有 `flow` / `cases` / `latest` / `whiteboard` 行为不变；本次职责拆分未将历史 cases 遥测编排全部迁移。

## `flow`：一段日志 → 一张图

```bash
# 本机安装根的一段运行
python tools/drawing/cli.py flow <安装根>/debug/maafw.log \
    --vision <安装根>/debug/vision \
    --from "2026-10-11 21:39:56" --to "2026-10-11 21:43:29"

# 只解析、不画图（父节点那一行也给全，末尾附「父节点评估」账）
python tools/drawing/cli.py flow <安装根>/debug/maafw.log --task-id 200000013 --list

# 同一份日志里多次运行：先看任务清单，再按进程 + 任务号定位
python tools/drawing/cli.py flow <安装根>/debug/maafw.log --list-tasks
python tools/drawing/cli.py flow <安装根>/debug/maafw.log --pid Px6448 --task-id 200000001

# 只看某段日志的识别记录（时间 / Px / reco_id / 节点 / 算法 / 命中 / 指标）
python tools/drawing/cli.py flow <安装根>/debug/maafw.log --pid Px6448 --task-id 200000001 --list-reco

# 重复轮次逐轮展开（默认把连续同形、无截图无失败框的轮次并成一列）
python tools/drawing/cli.py flow <安装根>/debug/maafw.log --no-overlay
```

### 参数

输入与窗口：

| 参数 | 说明 |
| --- | --- |
| `log`（位置） | `maafw.log` 路径；也可以是 zip 里的那份，见 `--vision` |
| `--vision` | 识别帧目录，或导出包（zip / 多卷）、或它们的父目录（如 `debug/`，目录里的 `*-partNN.zip` 会自动一起收）；可重复给本选项，每次一个路径（如 `--vision A --vision B`）；**默认取日志同目录的 `vision/`**，不想要画面加 `--no-thumbs` |
| `--on-error` | 失败现场图目录或导出包；可重复给本选项，每次一个路径（如 `--on-error A --on-error B`）；**默认取日志同目录的 `on_error/`**（本地 `debug/maafw.log` 旁边就有），没有才退到 `--vision` 同级的那个 |
| `--from` / `--to` | 时间窗；支持 `HH:MM:SS` 或完整时间戳 |
| `--task-id` / `--pid` | 只看某个任务 / 某个进程（`Px<pid>`）；任务号在各进程内复用，同一进程重启后也会复用。`--list-tasks` 会列出 `实例` 序号；同一 `(Px, task_id)` 有多个实例时用 `--from`/`--to` 圈定一段。两个过滤在列表模式同样生效 |

切分与折叠：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--anchor` | 自动 | 手动指定循环锚点（只影响分轮） |
| `--cut-on` | 自动 | 手动指定分轮节点（逗号分隔） |
| `--collapse` | 3 | 连续同节点折叠为「未命中 ×N」；`1` = 逐次各占一列 |
| `--repeat-threshold` | 2 | 出现次数 ≥ N 视为重要节点（图例里的深色） |
| `--min-round-len` | 2 | 一轮最少几步 |
| `--miss-min` / `--miss-max` | 5 / 8 | 连续未命中聚合成框的阈值 / 每列最多几个聚合框（`0` = 关掉上限） |
| `--max-rounds` | 不限 | 最多画几轮 |

版面：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--ports` | `pos` | 连线端口规则：`pos` 按相邻方向；`role` 是旧的按角色规则 |
| `--cols-per-band` | 0 | 一行放几列；`0` = 不换行，一直往右延伸 |
| `--no-thumbs` | — | 不贴缩略图 |
| `--no-parents` | — | 不写父节点那一行、不画分组框 |
| `--no-overlay` / `--overlay-min` | 开 / 2 | 关掉重复轮合并 / 连续同形轮 ≥ N 才合并 |
| `--thumb-height` `--box-width` `--box-height` `--gap-y` `--gap-error` `--gap-x` `--font-size` `--scale` `--title` | 各有默认 | 尺寸与标题 |

内容与外部：

| 参数 | 说明 |
| --- | --- |
| `--keep-internal` | 保留 agent 内部识别（`recognition/OCR/<uuid>`） |
| `--list` / `--list-tasks` / `--list-reco` | 只打印步骤 / 只列日志里的任务 / 只打印识别记录时间线（含 `best` 分数与同一条文本；日志没有 `reco [result=]` 时回退 `Node.Recognition.*` 事件，按 `(Px, reco_id)` 去重）。这三种列表模式**默认不关联遥测**（不联网、也不读本地库）；要关联加 `--telemetry`（`--telemetry-offline` / `--telemetry-issue` 也算显式遥测意图），只给 `--telemetry-refresh` 会按参数错误退出。`--pid` / `--task-id` 在 `--list-tasks` 里也生效 |
| `--mermaid` | 另出同名 `.mmd`（Mermaid 文本图） |
| `--no-stale-check` / `--version` | 关掉「疑似过时」检查 / 手动给基线版本（`vX.Y.Z`） |
| `--telemetry` `--no-telemetry` `--telemetry-offline` `--telemetry-issue` `--telemetry-days` `--telemetry-gap` `--telemetry-only` `--telemetry-max-age` `--telemetry-timeout` `--telemetry-refresh` | 遥测关联开关（画图时默认开，列表类模式默认关；默认 5 分钟内刷新过的库直接复用，不再起 sentry 子进程），见 [docs/telemetry.md](./docs/telemetry.md) |
| `--log-level` / `--log-file` | 工具日志（默认 `temp/logs/flow_from_log_<时间戳>_<pid>.log`；`none` = 只走控制台） |

产物：`temp/flow/<日志名>_<时间戳>.png`（使用默认目录时画完后按本轮对账清理无关文件，保留本轮产物、
输入与同 stem 现场图；旧 `manifest.json` 按无关文件删除）；`--out` / `--outdir` 改路径；`--out` 或
指向别处的 `--outdir` 不清空旧产物。本次绘制实际贴上的失败现场图会复制到 PNG 同目录的
`images/`（`<PNG stem>[_<时刻>].png`）；`--no-thumbs` 不贴图，`flow` 不导。版面与端口规则见
[docs/layout.md](./docs/layout.md)；读图前该知道的口径见 [docs/parsing.md](./docs/parsing.md)；完整入口→解析→绘制→落盘流程见 [docs/flow.md](./docs/flow.md)。

## `cases`：证据包 → 图（带 manifest 幂等）

```bash
# 一个 debug 目录
python tools/drawing/cli.py cases --case D:/MaaAshArms/debug --task-id 200000118

# 导出包（多卷一起给）
python tools/drawing/cli.py cases --case log_20261014-part01.zip log_20261014-part02.zip --task-id 200000118

# 只列出发现的证据包
python tools/drawing/cli.py cases --case D:/MaaAshArms/debug --list-cases

# 按遥测库批量出图（有证据包出完整流程，没有的出概览卡）
# 使用默认目录 temp/flow：按 manifest 增量，画完按本轮对账清掉无关文件/旧图/旧现场图
python tools/drawing/cli.py cases --telemetry-bulk
python tools/drawing/cli.py cases --telemetry-bulk --telemetry-offline --no-fetch-evidence
python tools/drawing/cli.py cases --telemetry-bulk \
    --evidence-dir D:/Downloads/evidence --evidence-dir D:/MaaAshArms/evidence

# 自定义目录按 manifest 增量（分步摘要一致就跳过，画完只清不属于本次 issue 集合的旧产物；不做整目录对账）
python tools/drawing/cli.py cases --telemetry-bulk --outdir temp/flow-archive
# 默认目录也只增量并保留旧产物、不做对账清理：--no-prune
python tools/drawing/cli.py cases --telemetry-bulk --no-prune
# 批量出图前显式整清绘图产物后全量重画（默认目录或自定义目录；不删 .log 与其它子目录）
python tools/drawing/cli.py cases --telemetry-bulk --outdir temp/flow-archive --clean-flow

# 只画某一段版本的 issue（条件可重复，按「且」叠加）
python tools/drawing/cli.py cases --telemetry-bulk \
    --telemetry-version ">=v1.0.0-beta.55" --telemetry-version "<=v1.0.0-beta.60"
python tools/drawing/cli.py cases --telemetry-bulk --telemetry-version "==v1.0.0-beta.52"

# 整份日志的全部任务各出一张；启动数 > 3 时先警告并要求输入 y 确认
python tools/drawing/cli.py cases --case D:/MaaAshArms/debug --all-tasks
```

### cases 参数

| 参数 | 说明 |
| --- | --- |
| `--case`（可多个） | 一个 `debug` 目录、一组归档（多卷一起给），或一份日志文件；`--telemetry-bulk` 时可选 |
| `--vision` / `--on-error` | 含义同 `flow`，默认取 `<case>/vision`、`<case>/on_error`（单份日志时取日志所在目录）；`cases` 仍可一个选项后跟多个路径 |
| `--outdir` | 产出目录，默认 `temp/flow`；使用默认目录时画完后按本轮对账清理无关文件（保留本轮产物、输入、manifest 与对应现场图；只读预览与 `--no-prune` 除外），指向别处时不清空、按 manifest 增量 |
| `--from` / `--to` / `--task-id` / `--pid` | 同 `flow`；`--all-tasks` / `--telemetry-bulk` 时 `--pid` 只画该进程的任务 |
| `--cut-on` / `--max-rounds` / `--collapse` | 同 `flow` |
| `--no-thumbs` / `--no-parents` / `--no-overlay` / `--overlay-min` / `--mermaid` | 同 `flow` |
| `--version` | 手动给「疑似过时」的基线版本 |
| 遥测组（`--telemetry` … `--telemetry-only`） | 同 `flow` |
| `--telemetry-version SPEC` | 只画版本满足条件的 issue，`>=` / `<=` / `==`（运算符可省，默认 `==`），版本写 `v1.0.0-beta.61` 或整串 release；可重复，多条按「且」叠加。口径与边界见 [docs/telemetry.md](./docs/telemetry.md) |
| `--local-release DIR` | 本地 release 安装目录（**可重复**；默认根 `D:/MaaAshArms`，环境变量 `MAA_DRAWING_LOCAL_ROOT` 可改，给的是**叠加**在默认根之上）：画证据包时用它的完整日志与 `vision/`、`on_error/` 辅助，**按内容认运行**（本机面板日志的 `event_id` + 证据包日志行在本地日志里逐字相同 + 同 task 与任务入口），认不出就不用。见 [docs/packs.md](./docs/packs.md) |
| `--local-log PATH ...` | 独立面板 log/logs 目录或单份 `.log`；支持多个路径、重复参数，可不传 debug |
| `--local-debug PATH ...` | 独立 debug 目录或单份框架日志；支持多个路径、重复参数，包含直属全部轮转日志，可不传 log；无需安装根。显式输入的配合与边界见 [辅助日志](docs/packs.md#本地-release-辅助默认开) |
| `--no-local-release` | 关闭所有本地辅助，只用证据包自己的文件；与显式 local-release/local-log/local-debug 互斥 |
| `--force` | 忽略 manifest，强制重画。默认不需要使用，脚本会自行识别重画范围 |
| `--clean-flow` | 批量出图（`--telemetry-bulk`）前先显式清空输出目录里的 `png`/`mmd`、`images/` 与 `manifest.json`，再整批重画（默认目录平时画完后按本轮对账清理，这里用于想先整清再画；自定义 `--outdir` 也用它）；同目录下 `explore-csv` 的 `.log` 与其它子目录不动 |
| `--no-prune` | 增量出图并保留旧产物（同时跳过默认目录的对账清理）；与 `--telemetry-version` / `--telemetry-issue` / `--task-id` / `--pid` / `--from` / `--to` 及 `--clean-flow` 互斥，冲突在任何副作用前以参数错误退出 |
| `--no-release-mark` | 不给产物名加「`_已修复待发版`」。默认会看 git：issue 的修复提交已经在最新 tag 之后（还没发版）时追加这段，见 [docs/packs.md](./docs/packs.md#已修复待发版改了但还没发版的-issue)；只改名、不重画 |
| `--evidence-dir DIR` | 批量模式找证据包的根目录（可重复，先给的先找；`temp/evidence` 永远兜底） |
| `--telemetry-bulk` | 批量出图：遍历本地遥测库所有未解决 issue，每个尽量出一张。默认目录也按分步摘要（输入/参数/解析/注记/疑似过时 + 两段代码摘要）增量跳过，画完后按本轮对账清理无关文件（保留本轮产物、输入、失败 issue 旧图与相关现场图）；自定义 `--outdir` 只做增量与归属清理，见 [docs/packs.md](./docs/packs.md#增量绘制与旧产物清理) |
| `--fetch-evidence` / `--no-fetch-evidence` | 本地缺证据包时是否自动 `evidence` 拉取（默认开，需联网） |
| `--list-cases` | 只列出发现的证据包 |
| `--all-tasks` | 按任务实例各出一张（同一 `(进程, task_id)` 跨重启复用时，各实例用独立时间窗隔离），文件名带 `_task<id>_px<进程>`；启动数超过 3 次时先警告并要求输入 `y` 确认（`echo y \|` 给交互式脚本用；`--telemetry-bulk` 不弹确认），见 [docs/packs.md](./docs/packs.md) |
| `--log-level` / `--log-file` | 同 `flow`（默认 `temp/logs/flow_cases_…`） |

产物：`temp/flow/<NAME>.png`（`--mermaid` 另出 `.mmd`），追加进 `temp/flow/manifest.json`；
现场图另复制一份到 `temp/flow/images/`（`<问题号>_<问题名>[_日志包].png`：遥测证据包优先，
遥测没图时用 `--case` 日志包里对得上的那张）。任何没有遥测身份的本地任务（含单包 `--case`）
也会把本次绘制实际贴上的现场图复制到同一目录，文件名与流程图 stem 一致、不带 `_日志包`
（流程图因「疑似过时」改名时，现场图沿用改名前 stem）；manifest 跳过或 `--no-thumbs` 时
退回按失败事件挑图（旧行为）。见 [docs/packs.md](./docs/packs.md#现场图images)。
使用默认目录时也按 manifest 增量：同一份输入重跑会跳过（`--force` 强制重画）；画完按本轮对账
清理无关文件（保留本轮产物、输入、失败 issue 旧图和对应现场图），`flow` 不使用 manifest，
所以旧 `manifest.json` 会被删。显式指向别处的 `--outdir`（或默认目录加 `--no-prune`）不做整目录
对账；批量模式在未加 `--no-prune` 时只按 `prune_artifacts` / `prune_scene` 删掉不属于本次 issue
集合的旧产物与旧现场图。
名字里可能带 `_已修复待发版`（提交已修、还没发版）或 `_疑似过时`（节点定义改过）；已修复待发版时不再叠加疑似过时标记，旧图正常增量重跑即可更新。命名规则、增量判据、批量模式的取舍、证据包布局见 [docs/packs.md](./docs/packs.md)。

遥测侧的入口是 `python -m tools.sentry.cli flow`，它转发到 `cases`，产出目录一致。

## `latest`：常用本地绘制方案（最近一次）

把历史会话里反复出现的“本地最近一次”选择做成命令：先扫本地 `debug/` 的当前与轮转日志，
按任务名和失败状态选出任务，再复用 `cases` 的渲染与 `images/` 现场图导出。默认**纯离线**
（不刷新遥测库），适合用户只给了安装根或 `debug/`、不想先找 `task_id` 的场景。

```bash
# 最新一次失败（task end ret=false；日志没有收尾时看任务窗口内的 on_error 现场图）
python tools/drawing/cli.py latest D:/MaaAshArms/debug --failed

# 某个任务最近一次：界面 label / 接口 name / entry 都认
python tools/drawing/cli.py latest D:/MaaAshArms --task 每日赠礼
python tools/drawing/cli.py latest D:/Downloads/debug --task Gift
python tools/drawing/cli.py latest D:/Downloads/debug --task TaskGift

# 最近一次失败所在的那次启动（同一 Px）整条任务链
python tools/drawing/cli.py latest D:/Downloads/debug --failed --run

# 某任务在窗口内每次运行各画一张（默认 --days 14，0=不限）
python tools/drawing/cli.py latest D:/Downloads/debug --task 启动游戏 --all --days 1

# 只预览选中任务，不画
python tools/drawing/cli.py latest D:/Downloads/debug --failed --list
```

不给路径时依次检查工作区 `debug/`、`D:/MaaAshArms*/debug`、`D:/AUTO-MAS/data/mfw/*/debug`、
`D:/Downloads/debug` 和 `MAA_DRAWING_LOCAL_ROOT/debug`；`PATH` 可以是安装根（含 `debug/`）、
`debug/` 目录本身或单份 `maafw*.log`。`--run` 只取**同一份日志、同一 Px** 的任务：一次启动
跨轮转日志时不会把 `.bak` 里的前半段拼进来。

### `latest` 参数

| 参数 | 说明 |
| --- | --- |
| `paths`（位置，可多个） | 安装根、`debug/` 目录或单份 `maafw*.log`；不给时用默认本地根 |
| `--task NAME` | 任务过滤：界面 `label`（每日赠礼）、`name`（Gift）、`entry`（TaskGift）都认，大小写不敏感 |
| `--failed` | 只选失败任务；失败 = `task end` 的 `ret=false`，没有任务收尾时用任务窗口内的 `on_error/` 现场图兜底（窗口右界不越过下一任务开始，避免把后一任务的现场图算到前一任务） |
| `--run` | 画基准任务所在那次启动（同一 `Px`）的全部任务；与 `--failed` 一起用时以最近一次失败为基准，仍画整条链 |
| `--all` | 把匹配到的每次运行各画一张（默认只画最近一次）；与 `--run` 互斥 |
| `--days N` | 只看最近 N 天内开始的任务（默认 14；`0` = 不限） |
| `--list` | 只列出选中任务（时间 / 进程 / task_id / 入口 / 状态 / 日志），不画图 |
| `--outdir` / `--no-thumbs` / `--force` / `--mermaid` | 同 `cases`；使用默认目录时画完后按本轮对账清理无关文件（保留本轮产物、输入与同 stem 现场图），`--list` 预览不清空 |
| `--no-telemetry` | 兼容旧命令写法；`latest` 默认纯离线，没有遥测可关 |
| `--log-level` / `--log-file` | 同 `flow`（默认 `temp/logs/drawing_latest_…`） |

产物与 `cases` 一致：`<outdir>/<任务名>_task<id>_px<进程>_命中日志[_疑似过时].png`；本次实际贴上的
现场图复制到同目录 `images/`。使用默认目录时画完后按本轮对账清理无关文件（全部候选成功才清理；
有失败保留旧内容）。

### 常用绘制方案速查

| 我要画 | 命令 |
| --- | --- |
| 本地最新一次失败 | `latest --failed` |
| 本地某个任务的最近一次 | `latest --task 每日赠礼` |
| 本地最近一次任务链 | `latest --failed --run` |
| 本地某个任务的所有运行 | `latest --task 启动游戏 --all --days 1` |
| 本地整份日志的全部任务 | `cases --case <debug/> --all-tasks` |
| 按版本批量重绘遥测图 | `cases --telemetry-bulk --telemetry-version ">=v1.0.0-beta.100"` |
| 单个遥测问题 | `python -m tools.sentry.cli evidence --issue PYTHON-XX` 后接 `cases --case temp/evidence/PYTHON-XX/debug` |

## `whiteboard`：白板图片统一成 png

```bash
python tools/drawing/cli.py whiteboard            # 转换 + 改写引用（默认 png）
python tools/drawing/cli.py whiteboard --check    # 只报告，发现非目标格式即 exit 1
python tools/drawing/cli.py whiteboard --dry-run  # 报告将要做什么，不改动
```

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--root` | 仓库根 | vault 根目录 |
| `--dir` | `docs/白板` | 扫描范围（相对 `--root`） |
| `--format` | `png` | `png` / `webp` / `jpeg`；默认 png 是因为 VS Code 插件只认 png |
| `--check` / `--dry-run` | — | 只检查 / 只打印计划 |

## 日志

三者都支持 `--log-level DEBUG|INFO|WARNING|ERROR` 与 `--log-file <路径>`：每次运行在 `temp/logs/` 下
按时间戳建一个日志文件（`<tool>_<YYYYMMDD-HHMMSS>_<pid>.log`），独立于 `temp/flow/` 与
`temp/telemetry/`；控制台只走 stderr，stdout 留给结果。`--log-file none` 只走控制台。

## 环境

画图需要 **Pillow**；发布包自带的解释器不含 Pillow，用装了 Pillow 的系统 Python 跑。

## 作为库调用

```python
from tools.drawing.lib.flow_from_log import FlowOptions, MediaResolver, render_flow

res = render_flow(
    log_text,                                  # 路径 / 正文 / 文本流都行
    vision=MediaResolver(["log-part01.zip", "log-part02.zip"]),  # 目录 / zip / 多卷 / 内存字节
    options=FlowOptions(t_from=t0, t_to=t1, task_id=200000118),
)
print(res.path, res.width, res.height, res.steps)
```

`FlowResult` 里有 `truncated_start`（日志只剩尾部）、`notes`（与图上第二行同一批注记，元素是
`Note(text, kind)`，`kind` 决定颜色）、`derived_from`（非空 = 步骤由识别记录合成）、
`out_of_order`（回跳行数）、`stale`（疑似过时的节点清单，`None` = 没做这项检查）。

## 更多

- **按场景选择绘图与遥测工作流（AI / 人工共用）**：[联动工作流](./docs/workflows.md)

- 模块分布、编写约束、本工具的功能取舍：[AGENTS.md](./AGENTS.md)
- 版面与端口：[docs/layout.md](./docs/layout.md)
- 解析口径（读图前先看）：[docs/parsing.md](./docs/parsing.md)
- 证据包、产物命名、批量模式：[docs/packs.md](./docs/packs.md)
- 遥测关联：[docs/telemetry.md](./docs/telemetry.md)
- 疑似过时：[docs/stale.md](./docs/stale.md)
- agent 缺位、失败框、角标、报错：[docs/signals.md](./docs/signals.md)
- 依赖与已知坑：[docs/pitfalls.md](./docs/pitfalls.md)
