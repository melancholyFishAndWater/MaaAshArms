# 证据包与产物（`cases`）

一个证据包进、一张图出。虚线是**可选**的遥测关联（`--telemetry`，默认开）：只影响文件名前缀、
注记和「疑似过时」的版本基线，没有它照样出图。

## 本地日志诊断图：命中日志

采用本地日志的流程图（直接传入的非遥测日志，或已核验匹配并实际采用的辅助日志）在文件名追加 `_命中日志`，
位于 `_已修复待发版`、`_疑似过时` 之前。未匹配成功或仍采用遥测包时不标。
`_命中日志` 只表示证据来源，不表示永久保留。增量清理按 manifest 的 `origin` 判定：`bulk` 批量遥测产物即使用了本地辅助，也服从本次版本/issue集合及重画替换清理；`case` 独立诊断的主图和现场图不随遥测批次删除（默认目录画完后按本轮对账清理时除外）。未知 origin 保守保留。旧记录缺少 origin 且带 `_命中日志` 时无法可靠区分归属，也保留，不按后缀反推批量来源。
使用默认产出目录 `temp/flow` 时画完后按本轮对账清理无关文件；要显式整清绘图产物用 `--clean-flow`（默认或自定义目录都可用）。此标记不表示业务执行成功。

## 输入输出工作流

```mermaid
flowchart LR
    subgraph IN["输入：一个证据包"]
        direction TB
        I1["debug 目录<br/>maafw.log · maafw.bak.*.log<br/>vision/ · on_error/"]
        I2["导出包 zip（可多卷 -partNN）<br/>debug/maafw.log + vision/ + on_error/"]
        I3["单份日志文件"]
        I4["遥测证据包<br/>temp/evidence/SHORT-ID/debug/"]
    end

    subgraph TEL["可选：遥测关联"]
        direction TB
        T1["本地遥测库<br/>temp/telemetry/issues/SHORT-ID.json"]
        T2["联网增量刷新<br/>（没库 / 没登录 → 跳过）"]
    end

    subgraph GEN["生成"]
        direction TB
        G1["读日志 + 图片<br/>横向 = 轮次，纵向 = 轮内顺序"]
        G2["遥测反查<br/>问题号 · release · 置信度"]
    end

    subgraph OUT["输出：按命名规则落一张图"]
        direction TB
        N1["NAME 规则<br/>问题号 或 任务名<br/>＋ _taskID ＋ _pxNNNN<br/>＋ 日志时间 ＋ 短指纹 ＋ _疑似过时<br/>（没有的项直接跳过）"]
        O1["temp/flow/NAME.png<br/>PNG，主产物"]
        O2["temp/flow/NAME.mmd<br/>Mermaid 文本图，--mermaid"]
        O3["temp/flow/manifest.json<br/>追加一条：指纹 / 计数 / 注记"]
        O4["temp/flow/images/<br/>失败现场图副本<br/>（遥测优先，日志包兜底）"]
    end

    I1 --> G1
    I2 --> G1
    I3 --> G1
    I4 --> G1
    T2 -.-> T1
    T1 -.-> G2
    G2 -.->|问题号当前缀 · release 当版本基线| G1
    G1 --> N1
    N1 --> O1
    N1 --> O2
    G1 --> O3
    G1 -.->|顺带导一份| O4
```

`NAME` 的优先级（问题号 → 任务名 → 目录名）与附加项的出现条件，见下面「产物文件名」。

默认一个证据包出一张图；加 `--all-tasks` 时按任务各自反查遥测、各出一张（文件名 stem 换成各自的问题号），
产物仍是 `temp/flow/NAME.png` + `.mmd` + 同一条 `manifest.json` 账目。

**manifest 与幂等**：`temp/flow/manifest.json` 记每条产物的指纹（日志内容摘要 + 渲染参数 +
`RENDERER_VERSION`）与计数。同一份输入重跑会跳过（输出"跳过（已画过）"）；改了渲染口径而不 bump
`RENDERER_VERSION` 就会命中旧记录跳过——见 [pitfalls.md](./pitfalls.md)。`--force` 忽略 manifest 重画。

## 输入包的读取规则

- 一个 `debug` 目录、一组归档（`-partNN` 多卷要一起给）、或一份日志文件；
- 目录里只有轮转后的 `maafw.bak.*.log` 也认（取 mtime 最新）；
- 截图/现场图默认取 `<case>/vision`、`<case>/on_error`；传单份日志文件时取日志所在目录的那两个
  子目录，也可用 `--vision` / `--on-error` 指定别处（能指目录、归档包或它们的父目录）；
- `on_error/` 会递归扫子目录：遥测证据包把每次失败的现场图放在 `on_error/<run_id>/`，
  只画某一次就 `--on-error <case>/on_error/<run_id>`（不指定则按节点名+时间就近匹配）；
- 包里有图、但都不在本窗口（时刻对不上）时，顶部注记会点出文件名与时刻，不硬贴到本次失败上。

## 批量出图（遥测库驱动）

以**整个本地遥测库**（所有未解决 issue）为驱动，一次出一批图。每个 issue 尽量出**完整流程图**：
日志包命中的按任务出；没命中的用该 issue 自己的证据包日志出；连证据包都没有才退概览卡。

```mermaid
flowchart LR
    subgraph IN["输入"]
        T1["本地遥测库<br/>temp/telemetry/issues/SHORT-ID.json"]
        T2["联网增量刷新<br/>（没库 / 没登录 → 跳过）"]
        L1["可选：日志包<br/>debug 目录 / 导出包 zip"]
        E1["可选：证据包<br/>temp/evidence/SHORT/debug"]
    end
    subgraph OUT["输出：每个 issue 一张图"]
        O1["有日志（日志包命中 / 有自己的证据包）：完整流程图<br/>temp/flow/SHORT.png"]
        O2["连证据包都没有：概览卡<br/>temp/flow/SHORT.png"]
    end
    T2 -.-> T1
    T1 --> O1
    L1 -.->|"日志包命中"| O1
    E1 -.->|"自己的证据包"| O1
    T1 --> O2
```

- **按版本筛**：加 `--telemetry-version ">=v1.0.0-beta.61"`（可重复，多条按「且」叠加）先把库里的 issue
  过一遍，只有命中的才进入后面的流程——没命中的不会被拉证据包，也不会出概览卡；`--case` 的包若**确定身份**
  且那个 issue 的版本不在范围内同样跳过（中/低置信的匹配不据此丢包）。写法与比较口径见 [telemetry.md](./telemetry.md)。
- **给了日志包**：先把日志里的失败在库里反查，**命中的 issue 按任务各出一张完整流程**
  （与 `--all-tasks` 同一个画法，文件名用问题号）。
- **没命中日志包的 issue**：用该 issue **自己的证据包**（`temp/evidence/<SHORT>/debug/` 里的
  `maafw.log` 尾部 + `on_error/`）画**完整流程图**——证据包就是那次运行的日志，不是"预览"。
  **本地没有就自动调 `evidence` 拉取**（默认开，需联网）；`--no-fetch-evidence` 关掉，
  `--telemetry-offline` 时也不拉。Sentry CLI 没登录（刷新库时报 `Not authenticated`）时同样不拉：
  终端给一次 `sentry auth login` 的指路，缺包的 issue 直接出概览卡，不逐 issue 重试。
  本地日志为 0 字节不算"已有日志"（`_pick_log` 跳过空文件）：批量侧会当作缺包自动重拉。
- **筛选版本时先核对证据包的版本**：issue 跨多个版本，本地包可能是它早先那次运行的。包内版本
  （清单 `event.release` → 日志「资源版本：」行）不在筛选范围内就**按最新事件重拉**；重拉不了
  （离线 / `--no-fetch-evidence` / 包不在 `temp/evidence` 下）或重拉后仍不符 → 这个包不用来画流程，
  退概览卡并在终端说明（判据：`cases/evidence.py` 的 `_usable_evidence_case`）。
- **证据包从哪找**：默认 `temp/evidence/<问题号>/debug`。`--evidence-dir DIR` 可重复，按给的
  顺序往后找，最后才回到默认目录；每个根下依次认 `<DIR>/<问题号>/debug`、`<DIR>/<问题号>/`
  直接放日志、根目录名本身就是问题号，以及 `<DIR>` 下文件名带问题号的归档（多卷一起给，
  目录优先于归档）。
- **只画失败的那个 task**：证据包尾部常连着同一次运行的多个 task
  （Train → Escort → Battle → Training），整段画会把它们接成一条链。定位顺序是卡片或包清单里的
  `failure_task_id`（在日志的任务列表里时）→ **清单当前 `event.id` 对应的 `events[].task_id`**
  （MaaFwApp 的 `failure_task_id` 常为 null，实测 PYTHON-6M：`events[0].task_id=200000072`）→
  失败节点所在的 task → 任务入口名（步骤 / `Node.NextList`）→ **`task end` 的 `entry` 匹配 title 里的
  `label`**（日志没有 task start / node done 时的兜底）→ **包清单里的 `failure_task_id` 即便不在任务
  列表里也用它**（Sentry 只留日志尾部，`node done` 被截掉的那个 task 仍能靠失败事件的活动区间夹住，
  实测 PYTHON-2P 按 200000058 画出 45 步）；都定位不到、且日志里多于一个 task 时退概览卡，不混画。
  **包里的日志根本没有这个 task 的记录时也退概览卡**：
 这时整段日志属于别的运行（实测 `PYTHON-33/35/36` 的包只有 MFA 面板行，三张图会画成一模一样的
  混合日志），不再把整段识别记录当成它的步骤。
- **任务级失败按入口名认 task**：标题没有 `(节点/阶段)` 时（`Maa task failed: Replays`），
  用 `Task<label>` 去匹配步骤或 `Node.NextList` 派发者（`TaskReplays`）。一条 trace 里常挂着
  好几个 issue（`PYTHON-V` 与 Escort/Entrust/Training 共用一条），不认任务就会把整段日志画成
  同一个运行里**第一个**失败的那个；同一入口跑过多遍时还要跟清单的失败时刻对得上，挑不到就退概览卡。
- **终端是 `BaseTaskStopError` 时按上游派发者分桶**：文件名带 `BaseErrorNext` 的派发者与 task，
  例如 `PYTHON-2H_EscortEnterHome_task200000004.png`——同一个 issue 的不同运行/任务上游不同，
  各成一张、互不覆盖。历史上不同运行用 `evidence --issue <ID> --event <id>` 分别取（见 sentry README）。
- **连证据包都没有**才退化成**概览卡**（问题号 / 标题 / 失败节点 / 次数 / 最后出现 / 资源版本 / 链接，
  有 `on_error/` 时贴现场图），并在卡上写明用哪条命令补完整输出。
- **概览卡的文件名按 issue 稳定**：`<SHORT>.png`（「已修复待发版」时是 `<SHORT>_已修复待发版.png`）。
  占用判据只看"这个名字上的记录属于哪个 issue"：同一个 issue 就复用原名，`last_seen` / `release` /
  渲染器变化都不换名。**磁盘上有同名文件但 manifest 里没有记录**（改名、旧版本、`--clean-flow` 之后
  又被旧图占位）时也按自己的旧图处理，直接覆盖——否则那张旧卡会永远占着规范名，新卡只能叫
  `<SHORT>_<哈希>.png`（实测 `PYTHON-V`：旧卡 25 次 / `.65` 留在目录里，新卡被挤到哈希名，用户看到的是旧内容）。
  只有名字上是**别的**产物（别的 issue 的记录、单包流程图的记录、认不出问题号的文件）才追加哈希让路。
- **默认目录按本轮对账、旧图缓存**：`flow` / `cases` / `latest` 使用默认 `temp/flow` 时，画完后
  保留本轮输入、本轮产物（含按 manifest 复用/跳过的旧图、批量失败 issue 的旧图）、`manifest.json`
  （`flow` 不用 manifest，旧文件删）与对应 `images/` 现场图。旧图、边文件和现场图移入 `temp/flow-cache/`；
  没被本轮用到的 `.log`、未知文件/目录递归删除，不跟随符号链接/目录联接。
  默认目录因此也跨轮复用 manifest 做增量（分步摘要一致就跳过）；要保留某轮旧图不参与对账，用指向
  别处的 `--outdir`、`cases --no-prune`（跳过默认目录对账），或 `--clean-flow` 显式整清后重画。
  非批量模式本轮有绘制失败或没有产出任何产物、批量模式空库（`cards` 为空）时跳过对账；输入就是
  输出目录或包含它（如 `--case temp/flow`、`--vision temp/flow`）时整次跳过，避免删到输入。
  判据与清理规则见下面的[增量绘制与旧产物清理](#增量绘制与旧产物清理)。
- 产物：每个 issue 一张 `temp/flow/<SHORT>.png`（`--mermaid` 另出 `.mmd`），同样记进
  `manifest.json`（与单包出图同目录、同账目）。

## 增量绘制与旧产物清理

一个产物要不要重画，由 `manifest.json` 里那组**分步摘要**决定（`flowlog/trace.py`）。
每一步各算一个 sha256 短摘要，整条轨迹再合成一个 `trace`：

| 阶段 | 谁算 | 内容 |
| --- | --- | --- |
| `parse_impl` | `cases/signature.py` | 读日志/解释数据那批模块的代码摘要（`logparse`、`model`、`notes`、`stale`、`constants`、`paths`、`tools/_pipeline_state.py`） |
| `raster_impl` | 同上 | 画像素那批模块的代码摘要（`layout`、`paint`、`draw`、`media`、`render`） |
| `input` | `cases/runner.py` | 选中的日志摘要、`case.describe()`、有没有 vision/on_error |
| `repo` | `cases/signature.py` | 仓库 `HEAD`：只当"要不要重新核对「疑似过时」"的开关，**不算数据步** |
| `options` | `flowlog/render.py` | `FlowOptions` 的非派生字段（窗口、`task_id`、`px`、版本、问题号、额外注记…） |
| `parse` | 同上 | `ParsedLog` 全量规范化（步骤名/顺序/候选/`task_id_`/`derived_from`/区间/回跳/截断计数/NextList 统计） |
| `notes` | 同上 | 最终注记列表（`(文本, 颜色)`，含遥测注记与失败现场图注记） |
| `stale` | 同上 | 「疑似过时」检查结果（节点、模块、提交） |
| `card` | `render_overview` | 概览卡的标题/字段/注记/现场图清单 |

**判定顺序**（终端会打 `跳过（…）` 或 `重画（…）`，括号里是第一个不同的是哪一步）：

1. `raster_impl` 变了 → 必须重画（数据一字不差，像素也可能不同）。
2. `parse_impl`、`input`、`options`、`repo` 都没变 → **不读日志**直接跳过
   （`parse_log()` 只读日志正文/窗口/task/px，这几样没变，解析结果必然相同）。
3. 否则读一遍日志，比 `input`/`options`/`parse`/`notes`/`stale`：全同 → 跳过（只是"读了但没用上"）；
   不同 → 重画，理由写清是哪一步变了。`repo` 只在这里当"要不要重新核对「疑似过时」"的开关：
   只提交了代码时走这一条，`stale` 没变就跳过。

**为什么像素那段要按代码摘要判**：改 `draw.py` 的框线颜色、`paint.py` 的字号，这次运行的每一步
数据都不变，图却不一样。数据步没法表达这件事，只能承认"这五个文件改了就得重画"。

**代码摘要按规范化 AST 算**（`cases/signature.py:module_digest`）：去掉 docstring、不带行号，
所以改注释、改文档字符串不会重画；改任何代码结构或字面量都会。

**清理旧产物**（`cases/output.py:prune_artifacts`，批量模式画完后执行）。每条 manifest 记录带
`issue`（问题号）与 `origin`（`bulk` / `case`），据此判断：

| 情况 | 动作 |
| --- | --- |
| 名字带路径分隔符（坏 manifest 防御） | 不动 |
| 记录没有 `issue`，文件名前缀也不是问题号 | 不动（单包按任务名命名的、用户自己放的文件） |
| 归属 issue 这次什么都没画出来（渲染失败、缺 Pillow） | 不动（保住上一轮能看的图） |
| 归属 issue 不在本次 issue 集合（版本筛掉 / 已 resolve / 库里消失） | 删 `png` + 同干 `.mmd` + 删记录 |
| 归属 issue 在集合里，但这条是**批量**画的（`origin == "bulk"`；记录里没有 `origin` 的老产物才退回看名字形状 `<SHORT>[_<问题名>].png` / `_疑似过时` / `_已修复待发版`）且本次没保留 | 删（被本次重画取代） |
| 归属 issue 在集合里，这条是**单包**画的（`origin == "case"`，例如 `PYTHON-3J_task200000005.png`） | 不动——`origin` 说了算，名字碰上批量形状也不删（实测被误删过一次：记录里的 `issue` 让"名字后缀"没算出来，于是所有在集合内的记录都被当成批量形状） |
| 记录指向的文件已经不在 | 丢掉记录（否则同名会一直被当成"被占用"） |
| **没有记录**、但名字正好是本工具的批量命名（`<SHORT>[_<问题名>].png` / `_疑似过时` / `_已修复待发版` 变体，问题名按本次遥测卡的 `label` 比），且归属 issue 不在本次集合 | 删 `png` + 同干 `.mmd`（记录丢了也要能清掉，否则旧图永远占着规范名） |
| 同上，但归属 issue 在集合、且本次已经用它换了个名字画过 | 删（被本次取代） |
| 同上，但归属 issue 在集合、本次没画出来 | 不动（保住上一轮能看的图） |

只动 manifest 里有记录的产物、以及**名字正好是上面那几种批量形状**的无主文件：`explore-csv` 的
`<csv 名>.log`、子目录、用户自己放的 png（认不出问题号）一律不碰。
删掉几个会在终端逐条打 `删掉旧产物（<理由>）：<文件名>`，收尾统计里也有一项 `清理 N 个旧产物`。

默认目录（`temp/flow`，含显式 `--outdir temp/flow`）不先跑 `prune_artifacts` / `prune_scene`，
统一由 `flowlog/paths.py:reconcile_outdir` 保留本轮集合（`kept`、失败 issue 旧图、对应 `.mmd` 与现场图、输入路径）。
`flowlog/cache.py` 将其他绘图移入同级 `flow-cache/`，缓存记录独立于当前 manifest。下次先按输入与参数摘要查找，
再核对渲染轨迹，命中才移回；无轨迹的旧图只归档，不按文件名猜。`flow` 的时间戳不参与匹配，
`cases` 与 `latest` 共用任务图缓存。需要 `.mmd` 却缺少边文件时重画。`--force`、`--clean-flow` 绕过复用。
缓存没有自动过期策略，清掉缓存目录只会让后续任务重新绘制。自定义 `--outdir` 不做这一步；
`cases --no-prune` 与只读预览也不做。保留集合怎么算见 `_failed_issue_files` / `_keep_scene_images`；
删不掉只打 warning，不阻断绘制。

`manifest.json` 里跟增量有关的字段（`schema` 现在是 2）：

| 位置 | 内容 |
| --- | --- |
| `cases.<文件名>.trace` | 整条轨迹的合成 sha |
| `cases.<文件名>.trace_stages` | 各阶段的分步 sha（上表那九个阶段，概览卡只有 `raster_impl` 与 `card`） |
| `cases.<文件名>.issue` / `.origin` | 归属问题号、`bulk` 还是 `case` 画的（清理用） |
| `images.<文件名>` | 现场图记录（`issue` / `source` / `sha256` / `from`…），见[现场图](#现场图images) |
| `signature` | 本次运行的两段代码摘要（下次启动会打「上次 … 变了」） |
| `bulk` | 本次批量的时间、`--telemetry-version` 条件、issue 名单、清掉了几个 |

终端开头的 `代码摘要：读取实现 …，绘制实现 …（上次 …）` 就是 `signature` 的对比结果：绘制实现变了
说明这批图要整批重画；只有读取实现变了则是"下一轮会多读一遍日志、数据没变照样跳过"。

**不做 / 边界**：

- 库里一个 issue 都没有、或版本筛完为空时**不清理**（那通常意味着刷新失败或条件写错，不能按空集合删目录）。
- 单包产物在批量里也会被删：issue 已不在本次集合时，它的单包图同样过期。
  默认目录对账会删掉不在本轮保留集合里的旧图（含单包产物）；不想让批量动它就换 `--outdir`，
  无版本/issue/task/进程/时间窗过滤时也可加 `--no-prune`（跳过默认目录对账）。
- 非批量模式只要本轮有绘制失败（`failed > 0`）就跳过默认目录对账、保留旧内容；批量模式非空 cards
  时单个 issue 失败会保住它的旧图与旧现场图（`failed_issues`），其余照常对账；空 cards 不清。
- 非批量模式本轮没有产出任何产物（`kept` 为空，例如 `--telemetry-version` 把唯一目标筛掉）也不对账；
  输入路径等于或包含输出目录时整次跳过（避免清理删到输入子树）。
- 图片内容不参与判据：`vision/`、`on_error/` 只记"有没有"，换了图不改名不改数量不会触发重画（要重画用 `--force`）。
- `repo` 只记 `HEAD`：提交后会把日志再读一遍核对「疑似过时」，标记没变就跳过（不会因为一次无关提交整批重画）；
  工作区里改了资源定义但没提交不触发。
- `RENDERER_VERSION` 仍按约定在口径变化时 +1，但增量正确性不再依赖它（摘要会自己发现代码变了）。

## 现场图（`images/`）

失败现场图（`on_error/` 里的 `2026.11.09-17.37.19.721_GiftChooseReverse.png`）是画图用的原始证据，
原件留在 `temp/evidence/<SHORT>/debug/on_error/<run_id>/` 不动——`--on-error`、概览卡贴图、
输入摘要都还在读它。为了让读图的人不用进证据包里翻文件，画完之后**复制**一份到 `<outdir>/images/`：

| 项 | 规则 |
| --- | --- |
| 来源 | **遥测证据包优先**（`temp/evidence/<SHORT>/debug/on_error/`，缺包时先按 `--fetch-evidence` 拉）；遥测包里没图时（`attachment.status` 不是 `attached`，实测 `PYTHON-3B`/`PYTHON-3C`/`PYTHON-3E` 都是）才用**补充日志包**——这次实际画成的那份日志的 `debug/on_error/`（`--case` 给的包，或本地 release 认出来的那次运行） |
| 缺图重拉 | 卡片说 `attachment_status=attached`、包里却没有图，通常是**上次下载失败**（实测 `PYTHON-3H` 的 `SSL: UNEXPECTED_EOF_WHILE_READING`）——批量出图会**重拉一次**（`evidence` 的增量判据是"这个 run 的图在不在磁盘上"，重跑只重试失败的那份）；离线 / `--no-fetch-evidence` / Sentry 没登录时不试，一轮只重试一次 |
| 挑哪张 | 锚点是**这次画出来的那次运行**的失败时刻：解析图上那份日志，取最晚的一条失败事件（`Task timeout` / `invalid node id` / `node not completed` / 动作失败 / `PipelineNode.Failed`）；日志里没有失败事件时才退到证据包 `event.received`、再退到卡片的 `received`。锚点来自失败事件时只认离它 **15 分钟**内的图（`scene.MATCH_SECONDS`），离得远的宁可不导——一个包里躺着这个 issue 历次运行的图，画的可能是历史那一次（实测 `PYTHON-3J`：图是 01:14 那次、包里最新事件是 13:51，12 小时）。挑中后再带上与它同批（±60 s）的几张、最多 4 张，标题里的失败节点优先；不知道失败时刻时只取最新那张 |
| 名字 | `<问题号>_<问题名>[_日志包][_<时刻>].png`：`PYTHON-1E_Gift.png`、`PYTHON-3B_Reward_日志包.png`、`PYTHON-1E_Gift_日志包_20261109-173719.png`。问题名与流程图同一条规则（标题里的任务名）；来自日志包的加 `_日志包`，与遥测自带的那张分开；一次导多张时加抓图时刻，同秒的再加序号 |
| 增量 | 同名且 sha256 相同就不重写（mtime 不动，看图工具不会重新解码） |
| 清理 | 与产物同一套归属判据（`cases/scene.py:prune_scene`）：issue 不在本次集合 → 删；issue 在集合、这一轮也导出了图，但**这张**没被确认、且它是批量导的（`origin == "bulk"`）→ 删（被新的失败取代）；**单包导的（`origin == "case"`）不动**；这一轮一张图都没拿到 → 留着；`--clean-flow` 时整个 `images/` 一起清。默认目录画完后还会按本轮保留集合对账：保留本轮确认的图、失败 issue 与当前未拿到新图 issue 的旧图，其余旧现场图删掉 |
| 记录 | `manifest.json` 的 `images.<文件名>`：`issue` / `label` / `source`（`telemetry` / `pack`）/ `origin` / `sha256` / `from`（来源成员名）/ `copied_at` |

没有遥测身份时（单包 `--case`、`--all-tasks`、批量里没命中 issue 的任务）按流程图
产物 stem 命名，见下面的「本地任务现场图（无遥测身份）」；`flow` 同样按 PNG stem 复制
本次实际贴上的现场图（`<PNG stem>[_<时刻>].png`），`--no-thumbs` 不贴图所以不导。

### 本地任务现场图（无遥测身份）

没有遥测身份的绘制（单包 `--case`、`--all-tasks`、批量里没命中 issue 的任务）：

| 项 | 规则 |
| --- | --- |
| 触发 | 只对 `annotation.chosen` 为空的任务（有 issue 身份的仍走上面的 `_scene_for`，不重复导）。优先用本次绘制实际贴上的现场图（`flowlog` 的 `scene_images`）；manifest 命中跳过或 `--no-thumbs` 时回落到失败事件：该任务按 `(px, task_id)` 解析后，日志窗口内要有失败事件（`event.kind == "event" and not event.completed`，与 `cases/cli.py:_failure_time` 同一判据）；没有失败事件不导 |
| 来源 | 实际贴图那一支来自 `draw.py` 的 `thumb_of`（角标 `失败现场` 的条目）；回落那一支显式 `--on-error` 优先，否则用**实际画成的那份 case** 的 `on_error/`（本地 release 辅助认出来时就是辅助 case 的 `on_error/`）。目录、zip、父目录与渲染器同一套 `MediaResolver` 解读：`scene_entries()` + `select_scene(..., when=失败时刻, node_name=失败节点名(有就给), max_gap=MATCH_SECONDS)`，同批 ±60 s、最多 4 张 |
| 名字 | 与该任务流程图产物的 stem 一致（`out_filename()` 去扩展名，例如 `TaskFactory_task200000004_px26132_命中日志`）；流程图命中「疑似过时」被 `stale_name()` 改成 `X_疑似过时.png` 时，现场图沿用改名前的 stem（`out_filename()` 的结果）。多张时追加抓图时刻 `_20261109-173719`（`scene_clock`），同秒再冲突加 `-2`；**不带** `_日志包`（本地任务全部来自日志包） |
| 记录 | `manifest.json` 的 `images.<文件名>`：`issue` 空串、`label` 空、`source: "pack"`、`origin: "case"`，另补 `task_id` / `px` / `entry` 便于核对 |
| 增量与清理 | 同名且 sha256 相同不重写；本地图 `issue` 为空，`prune_scene` 不会碰它；默认目录对账按本轮 `export_local_scene` 返回名保留，未确认的旧本地图随目录对账删除；`--clean-flow` 仍只配合 `--telemetry-bulk`，会整个清空 `images/` |
| 跳过绘制 / `--no-thumbs` | manifest 命中、`run_case` 返回跳过，或没有实际贴图（`--no-thumbs`）时，按上面的失败事件回落导图；stem 用任务的 `out_filename()` 稳定得到，不依赖 `run_case` 的返回值 |

## 本地 release 辅助（默认开）

Sentry 证据包是别人那次运行的**截断切片**（`vision/` 被 MFA 跳过、日志只留尾部）；如果那次运行
就发生在本机，本地 release（默认 `D:/MaaAshArms`）里留着**同一份运行**的完整日志和画面帧，画出来
的信息量大得多。默认就去找，认不出就不用。给的 `--local-release` **叠加**在默认根之上（可重复）：
一个根只装得下一台机器的 `debug/`，几次导出的 `debug/` 分开放时，就把它们都传进来。

也可以不整理安装根，直接指定分离的面板 `log/logs` 与框架 `debug`：

```powershell
python tools/drawing/cli.py cases --telemetry-bulk --local-log D:/Downloads/logs E:/exports/logs --local-debug D:/Downloads/debug E:/exports/debug
# 单份日志和重复参数同样支持；只提供 debug 也能按证据包原文对账
python tools/drawing/cli.py cases --case temp/evidence/PYTHON-XX/debug --local-debug D:/Downloads/debug/maafw.log --local-debug E:/exports/debug
```

`--local-log` 与 `--local-debug` 各接受多个路径、可重复；可以只传其中一类。所有显式 log/debug 合成一个辅助池，不要求共同父目录，也不按输入顺序一一配对。只传 log 时只能提供面板事件证据，不能凭空还原框架流程；只传 debug 时可逐字内容匹配，但不能走缺失遥测包的事件取证。显式池不会借用其他安装根的面板事件，防止跨来源仅按时间关联。目录只扫直属日志、不递归纳入 agent 子目录；框架图片从命中日志旁的 `vision/`、`on_error/` 取。

显式路径不存在或不是受支持的日志输入时报错；空目录提示无可用日志。它们与 `--no-local-release` 互斥；旧安装根与默认根行为保持不变。

**只按内容认，不按时间**：同一个时刻可能有好几个用户都在跑同一个任务，按时间挑就会把别人的运行
当成这次；本地轮转日志的文件名又是"轮转时刻"、不是内容区间。所以认身份只用下面三条：

1. **本机事件号**：失败事件会被本机面板日志（`logs/log-*.log`）记一行
   `[Telemetry] 失败事件已加入发送队列：event_id=<32 位>`，只有产生它那台机器会打。
   证据包的 `event_id` 在里面 → 这次运行确实发生在本机（图注里会写"面板日志 log-2026… 记着这个事件"）；
   不在也不排除（面板日志会被轮转清掉），继续看下面两条。
2. **日志行对账**：从证据包日志里取几行独特行——`PipelineTask node done`、`Task timeout`、
   `invalid node id`、`node not completed`、`reco [result=`，在本地各份 `debug/maafw*.log` 里找
   **逐字出现**的那一份；有失败行的包还要求那一行也在（一次运行跨日志轮转时，只有前半段的日志不算）。
   **事件总线那两种行不算**（`!!!OnEventNotify!!!` / `ctx_event_sink`）：同一次识别会被两个进程各写
   一份、格式不同，逐字比对必然对不上。
3. **`task_id` 复核**：给了 `task_id` 时，那份日志里必须真有这个 task（`task_id_=<id>` /
   `"task_id":<id>` / `task_id=<id>`，后面不能再接数字）。**它比失败行锚定更硬**：一条 trace 上常挂着
   好几个 issue（实测 `PYTHON-1E` 与训练/委托那几个共用一条），包的日志切片里失败行可能属于**另一个**
   任务；这时按失败行挑会挑到别的运行那一份，而真正跑过这个 task 的是轮转掉的另一份日志
   （实测 `maafw.bak.2026.11.09-17.51.32.668.log` 里有 task 200000004，从 17:33:44 跑到 17:37:19）。
   给了 task 时失败行只在候选之间优先，选中后若不是它，终端会打一行"按 task 定位到 …"。
   **任务入口也要对**：`task_id` 会跨进程/跨任务复用（实测 `PYTHON-57`：同一天 08:23 的
   `TaskMaintenance` 与 20:59 的 `TaskFeidu` 都是 200000004），所以画遥测卡片时把
   `Task<label>` 作为 `entry` 一起传入，要求同一份日志里 `task_id` 与入口同行出现；只有 `--case`
   没有卡片身份时才退回只按 task 号复核。

对上**唯一**一份才用；对上多份或零份就不参与，日志里写清原因。时间只在"没有事件号"时用来
**缩小候选范围**（先看哪些日志的内容区间盖住这个包），从不单独决定是哪一次。

遥测包缺失、标题或 event_id 错配时，批量绘图会先尝试**独立本地事件取证**，不直接退概览卡：
当前卡片的 event_id 必须存在于本地面板日志，并且其前 10 秒内在本地框架日志找到同任务入口唯一的失败收尾
（`task end ret=false` 或 `Tasker.Task.Failed`）；随后按 task_id、进程与失败时刻过滤，用本地完整日志及图片绘制。
默认 `temp/evidence` 下的包、在线且未关 `--fetch-evidence` 时，会先按最新事件重拉一次
（`evidence` 的增量判据是 `event.id`，普通重拉就会重下日志）；重拉后仍不一致才按下面路径弃用。
离线、包不在默认根或 Sentry 不可用时不重拉，并在终端说明原因。
这条路径不使用错配包的 task_id、release 或附件。没有当前事件号、只有同名成功任务或存在多个失败候选时仍拒绝，
不能把另一趟运行画成当前事件。

认出来之后，先比较同 task、同窗口内的完整度：真实 node-done 步骤数优先，其次步骤与事件覆盖量，最后比较无法解析的截断条数；本地更完整才替换，持平保留原来源。

认出来之后：用本地那份完整日志渲染，图片取本地同目录的 `vision/`、`on_error/`；图上加两行注记
（注记逐行截断，所以拆成两条）：`本地 release 辅助：maafw.bak.<时间>.log` 与
`<N> 行逐字相同、task <id>[、本机事件]`。
本地也画不出（那个 task 的记录不在这份里）就自动退回证据包，两条都失败才退概览卡。

| 项 | 作用 |
| --- | --- |
| 默认 | 读 `D:/MaaAshArms`；目录不在就只用证据包，不报错 |
| `--local-release DIR` | 再叠一个安装目录（**可重复**）：一个根只装得下一台机器的 `debug/`，用户把几次导出的 `debug/` 各放一处时，用多个 `--local-release` 一起参与对账。根之间没有先后，仍只按内容认；两个根装着同一份运行（文件名与对上的行数都一样）算同一份，各装一份不同的运行则都不采用 |
| `--local-log PATH ...` / `--local-debug PATH ...` | 独立面板/框架日志目录或文件，各可多个、可重复；显式输入联合成池，不要求共同父目录 |
| `--no-local-release` | 完全不用本地辅助；与三个显式辅助参数互斥 |
| 环境变量 `MAA_DRAWING_LOCAL_ROOT` | 替换默认安装根；仍与显式 `--local-release` 及独立辅助池叠加 |

**产物名不变**（同一个 issue 只该有一张图）。用了本地日志后输入变了，`manifest` 的指纹不同：
同名文件会被判成"另一份输入"，于是追加日志时间/短路哈希另存一张——旧的证据包版本不会被覆盖。
`--case <多份日志的目录>` 时，给了 `--task-id` 会按"哪份日志里有这个 task"挑（不止一份对上时
回到默认：确切名优先，否则 mtime 最新），并打出选了哪份。

## 产物文件名

`<问题名或任务名>[_<问题名>][_task<id>][_px<进程>][_已修复待发版][_<日志时间>][_<短指纹>][_疑似过时].png`，
优先级：

1. **遥测问题名**：证据包目录名就是 issue 的 `short_id`（`temp/evidence/PYTHON-1Z/` → `PYTHON-1Z`）；
   `--case` 指到 `debug/` 那层时往上找一层，归档来源看文件名（`PYTHON-1Z-part01.zip` → `PYTHON-1Z`）。
   认不出的目录名（`20261019`、`debug`）不算问题名。

   **问题号后面带一段问题名**：遥测卡标题里的任务名（`Maa task failed: Reward` → `Reward`，
   `Maa task failed: Entrust (EntrustBranchChapter/recognition)` → `Entrust`），产物叫
   `PYTHON-3B_Reward.png`、`PYTHON-1N_Factory.png`——读图的人不用回查标题就知道画的是哪个任务。
   已经带了任务名（`--case` 里从日志认出来的、或显式 `--task-id`）时不重复加；问题名里有空格或
   标点的部分换成 `-`。**概览卡同样带**：`PYTHON-3B_Reward_已修复待发版.png`。

   **问题一旦关联上遥测，就按遥测的命名规则走**：`--telemetry` 反查命中、或 `--telemetry-issue`
   指定后，前缀直接是 issue 的 `short_id`，与 `temp/evidence/<SHORT-ID>/` 同一套，不再回落到
   目录名/任务名。`--all-tasks` 时**每个任务各自反查**（只认该 task 自己的 `task_id`），
   所以同一次运行里的两张图可能带不同的问题号——那是真事，不是名字串了。
2. **任务名**：日志里 `Tasker.Task.*` 事件的 `entry`（`TaskTrain` 这种）。给了 `--task-id` 时只认那个
   task 的 `PipelineTask node done [...] [task_id_=N]` 行，取其中的入口型节点名（`Task*` 开头）。
3. **证据包目录名**：前两者都没有时的兜底。

同名处理（任一条命中就追加日志时间 `_20261024155229`，即 `--from`/`--to` 或日志第一行的时间戳）：

- 磁盘上已有同名文件、且不是本工具画的（manifest 里没登记）；
- manifest 里同名条目登记的是**另一份**日志（日志指纹不同）。

时间标签也冲突时再追加日志短指纹（`_6d990a8f6cdf66b6`），保证结果确定、不覆盖别人的产物。
同一份日志 + 同一套参数仍落在原名上，manifest 幂等不变。

**文件名不再带 `flow_` 前缀**（v10）：产物本来就在 `temp/flow/` 下，前缀只是重复。旧产物
（`temp/flow/flow_*.png`）不会被自动改名；使用默认目录时会在本轮对账中按无关文件清掉，显式
`--outdir` 指向别处或 `cases --no-prune` 时需自己清。

**「疑似过时」命中时，`_疑似过时` 追加在文件名最末尾**（扩展名之前）：`X.png` → `X_疑似过时.png`，
带时间标签时是 `X_20261024-031849_疑似过时.png`。后缀用中文，文件名本身就写清这是哪一类产物。
这个后缀**只能等画完才知道**（检查要拿到日志里实际跑过的节点名），所以是渲染后 `os.replace` 改名，
`.mmd` 跟着一起改；幂等检查同时认 `X.png` 与 `X_疑似过时.png` 两种名字。

## 「已修复待发版」：改了但还没发版的 issue

`issue-resolve` 判定"打新 tag 会关掉哪些 issue"用的那段提交，画图这边也认：某个 issue 的
`Fixes` / `Closes` / `Resolves` 已经进了**最新 tag 之后**的提交（最新 tag 之后没有提交时退回
`<次新 tag>..<最新 tag>`），它就在产物名里加一段 `_已修复待发版`。Sentry 上它仍是
`unresolved`（带修复的版本还没有发布可关联），所以批量出图照旧会画——图还是失败现场，
只是名字直接写清"已经修了、等发版"，不用再翻提交。

判据实现在 `tools/sentry/lib/issue_resolve.py` 的 `fixed_in_unreleased()`（静默版），
画图侧由 `cases/release_mark.py` 消费：**同一段提交、同一套提取规则**，两边不会给出不同答案。

```
PYTHON-3D.png                         ← 没修 / 已发版
PYTHON-3D_已修复待发版.png             ← 提交里已 Fixes，等发版
PYTHON-1Z_task200000001_已修复待发版.png
```

**「已修复待发版」优先于「疑似过时」。** 命中明确修复标记的 issue 不显示文件名后缀、顶部注记或节点名中的「疑似过时」，仍保留资源版本、历史日志与失败现场。未命中修复标记时照常检查疑似过时。

- 修复状态通过 `stale_check` 选项进入增量摘要：状态变化时重新核对/渲染，旧图内的疑似过时文字不会仅靠改名留下。
- `output.find_existing()` 仍负责寻找旧名字和旧指纹；内容未变的情况下可复用产物并通过 `rename_artifact()` 收敛名字。
- 旧的双后缀产物会在下一次正常增量绘图中迁移，无需 `--force`。

开关与边界：

| 项 | 行为 |
| --- | --- |
| 默认 | 开。只看 git，不联网、不读遥测、不改 Sentry |
| `--no-release-mark` | 不加标记（不想让 git 状态影响产物名时用） |
| 没认出问题号的图 | 不加（按任务名/目录名命名的图没有 issue 身份） |
| 读不出 git（不是仓库 / 没 tag 且没新提交 / git 不可用） | 当没有标记，出图行为与不带这个功能时一致 |
| 启动日志 | 打一行 `已修复待发版（v1.0.0-beta.71..HEAD）：PYTHON-3A、…`，或在没命中/关掉时说明原因 |

**`--all-tasks`：按任务实例逐个输出，一个实例一张图。** 不加这个参数时整份日志混画一张
（跨多次运行的任务会叠在一起）；加了之后先 `scan_tasks()` 扫出所有任务实例（旧式
`task start` / `PipelineTask node done` 与事件总线 `Tasker.Task.*` / `Node.PipelineNode.*`
都认），再逐实例渲染，文件名带 `_task<id>_px<进程>`：

```powershell
python tools/drawing/cli.py cases --case D:/MaaAshArms/debug --all-tasks
# temp/flow/TaskTrain_task200000030_px30992.png          ← 遥测没匹配上时用任务名
# temp/flow/PYTHON-1Z_task200000001_px15316.png           ← 匹配上就用问题号（遥测命名规则）
# temp/flow/PYTHON-2H_task200000001_px6448.png            ← 同号不同进程，各画各的
```

`task_id` 在每个进程里从同一个基数重新分配，同一进程重启后也会复用；所以同名不同实例
（进程号也相同）还会靠各自的时间窗（到下一个同号实例开始前）分开，冲突时文件名再追加日志时间
标签/指纹。单实例任务沿用原参数与文件名，不因这一规则改名。

**多次启动确认（`--all-tasks` 专属，`--telemetry-bulk` 不加）**：先 `scan_tasks()` 按不同的
`px` 数"启动"。`1 <= 启动数 <= 3` 直接画，打一行 `整批：N 次启动、M 个任务 → M 张图`；
`启动数 > 3` 先向 stderr 打警告（日志/证据包名、列出前 5 个进程的时间范围、其余概括为「另 N 次」、任务数、`task_id` 在各进程内
复用因此 `--pid`/`--task-id` 单选容易指错），然后读一行 stdin，只有 `y`（去空白、忽略大小写）
才继续；其它输入（含 EOF、空行、`n`）打印"已取消"并以 **exit 2** 返回。取消发生在任何产物
副作用之前：不联网刷新遥测库、不创建/清空 `--outdir`、不写 `manifest`、不导图；`temp/logs/`
下的工具日志文件照旧先建，不算产物。**没有 `--yes` 自动确认开关**，脚本里要确认就用
`echo y | python tools/drawing/cli.py cases ...`。阈值是模块级常量
`BATCH_START_CONFIRM_THRESHOLD = 3`：常规 CI 版本一般只有 2~3 次启动（本机 `debug/maafw.log`
实测 12 次启动 / 74 个 `(px, task_id)`），更多次通常说明不是常规 CI 包，先防止传参错误。
`--pid` 会在数启动之前先把任务缩到该进程：`--all-tasks --pid Px…` / `--telemetry-bulk --pid Px…`
只画该进程的任务，启动数通常降到 1，不再要求确认。

**带 `--task-id` 时文件名只写 `_task<id>`、不写任务名**：一个 issue 里常有多个任务失败（实测
`PYTHON-1Z` 有 6 个），而那个 task 的入口行不一定在导出的那一段里（实测 200000007 只留下
`BaseReturnHome`，它不是任务入口）——`task<id>` 唯一且一定对，宁可少一个名字，不放一个可能错的名字。
