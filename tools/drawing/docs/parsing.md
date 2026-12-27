# 解析口径（读图前先看这里）

日志里有什么就画什么。以下几条决定了图上的字面含义与"为什么少了/多了某几步"。

- **主动结束**：`StopTask` 成功后可能直接出现 `need_to_stop`，没有 `PipelineTask node done`。
  按 `Node.Action.Succeeded` 的 `(Px, task_id, action_id)` 补画一次，已有完成记录时不重复。
  对应识别以同任务的最终识别事件为准（`inverse` 反转前原始 `box` 可为空）。仅有停止请求不推断动作成功。
- **父节点的来源**：`Node.NextList.Starting/Succeeded/Failed` 事件（`name` = 正在评估 next 表的节点、
  `list` = 那一刻排着的候选）。它是**调用图不是树**；套框与配色见 [layout.md](./layout.md)。
- **jumpback 栈深**：`push jumpback_stack: X` 的 X 是刚被 `[JumpBack]` 候选命中的节点的
  **派发者**（`pre_node_name`，即父节点），不是候选名；`pop jumpback_stack: X` 同名。画图按
  `(Px, Tx)` 读入顺序把 push/pop 演成栈深（从 1 起），在对应父节点分组角标上写
  `1 jp-<父节点名>`；没有 push/pop 行不标，不能从候选表的 `jump_back` 字段推断。
- **"卡在派发层"要点名**（图第二行 + `--list` 末尾的「父节点评估」账）：`Node.NextList` 分三种事件——
  `Starting`（开始评估）、`Succeeded`（有候选命中）、`Failed`（整张候选表一个都没命中）。
  **同一条候选表连续 `Failed` 就是"任务一直重试候选、没有任何子节点跑起来"的直接证据**，而 `reco` 行
  不带 `task_id`，这是唯一能说清那段时间在干什么的数据。
  - 图上的注记形如「`TaskReplays` 的候选表 13 轮全未命中（候选 `ReplaysInit ・ …`），跑起来的候选：
    `LoopErrorByTimes`」；只报 `Failed ≥ 2` 的派发者（1 轮无命中是循环推进的正常现象），最多两条，
    且只在"图只涉及一个 task"时报。
  - `--list` 末尾追加 `--- 父节点评估（Node.NextList）---`：按派发者列出 `未命中 N 轮 / 开始 N /
    命中 N` 与**真实候选表**（取全未命中那一轮的 `list`——入口轮是 `[自己]` 的自派发，不能当候选表）。
  - 实测（`PYTHON-J`，task 200000167）：只有 2 条 `PipelineTask node done`，但 `TaskReplays` 的候选表
    **13 轮全未命中**、`LoopErrorByTimes` 随后 → `BaseTaskStopError`——旧版图只看得到末尾两步。
- **按时间重排**：日志时间戳回跳时（Explore 导出的 CSV 是分块拼接的）先按时间戳稳定排序再解析，
  图上印一行「日志时间戳有回跳，已按时间重排（N 行）」。不再有"遇到第一条晚于 `--to` 的行就停"这一步——
  它会把窗口内的记录整段丢掉，还报成"窗口内没有记录"。
- **仅事件模式**：日志里没有 `PipelineTask node done`（Sentry 导出就是这种）时，用识别记录
  （`reco [result=]`）合成步骤，图上印「由识别记录还原」。此时默认按 `--collapse` 把连续同节点的
  识别折成一格（`未命中 ×13`）；`--collapse 1` 保留每次识别各占一列。`reco` 行里没有 `task_id`，
  能取到该 task 的起始行就夹住范围，取不到会印一行提示。
  **取不到范围、而日志里又看得出是别的 task**（`Node.NextList` / 任务事件带 task_id，且一条都不属于
  这个 task）时**不合成**：这段识别记录全属于别的任务，硬画出来就是同一份"全任务混在一起"的日志
  （实测 `PYTHON-33/35/36` 的包只留了 MFA 面板行，三张图除了标题一模一样）。调用方会因此退概览卡。
- **复合识别的子识别不算候选**：`BaseBranchError` 那类 `Or` / `And` 引用别的节点时，框架会真的跑一次
  被引用节点的识别，日志里就落下它们各自的 `reco [result=…]` 行（实测 `PYTHON-3H` 的 task 200000107：
  `BaseProbeReward` / `StartUpClickLogin` / `BaseClickRewardTap` / `ReplaysBranchFormation` 等 17 个名字、
  150 条）。判据只看 `Node.NextList`：本任务的**候选表**（`real_candidates`）+ 派发者本身才算"这个任务
  评估过的东西"，落在任务判定窗口内、又不在这个集合里的 `reco` 直接丢掉——否则图上会多出「未命中 ×9」
  这样的框，读图的人会以为任务在等这些页面（实际在评估的是 `BattleClickReplenish` 的候选表）。
  两条限定的目的都是不误删：**没有 `Node.NextList` 的日志**（Sentry 导出的常见形态）全留；
  **整段日志模式（不给 `--task-id`）** 也不动——那时候选集只是各任务的并集，拿它判"是不是候选"会误伤。
- **派发链模式**（再退一步）：日志里连 `reco` 行都没有、只剩事件总线时（Sentry 有时只留这一段：
  实测 `PYTHON-31` 的包在失败的那 95 秒里只有 `Node.*` 事件），用该 task 的 `Node.NextList.*`
  派发记录还原——**一个派发者一步**，按第一次派发排成一条链，图上印「由 NextList 派发记录还原」。
  能还原的只是"依次派发了哪些节点"，不是完整执行顺序；候选表一次都没成功过的那个节点画成
  「未命中」（`kind=miss`），"卡在派发层"的候选表账照常由 `stall_notes` 出。父节点按链上前一步
  推出来（`parent_source=chain`，单列记账，不算进"父节点没找到"）。仅事件日志若没有 node-done，
  但有本任务的 NextList 和带 task ID 的终止事件，则先以两者建立任务窗口，避免把后续任务的
  无归属错误事件混入；现场图也按该窗口判定，而不是按合成链中各节点首次出现的时刻判定。
- **运行期覆写建出来的节点**：`agent/shared/generic.py:BaseErrorNextReco` 在同一个 next 连续
  10 轮没命中时调 `context.override_pipeline()`，建出 `<父节点>ErrorNext`（`DirectHit` +
  `BaseTaskStopErrorAct`）并把父节点的 `next` 改成它。这类节点只存在于运行期，
  `assets/resource/pipeline/` 里永远没有。框架把覆写内容原样打进日志（两种写法：
  `handle_context_override_pipeline … "pipeline_override":{…}` 与 `Context::override_pipeline
  … [pipeline_override={…}]`），解析器从里面取出被覆写的**节点名**记进 `ParsedLog.override_nodes`
  （内部识别/动作 `recognition/*`、`action/*` 剔掉；导出裁断的行解析不出就跳过，不猜）。
  用途只有一个：「疑似过时」据此把"pipeline 里找不到"的节点分成「运行期合成」与「真的改名/删除了」，
  见 [stale.md](./stale.md)。
- **识别记录时间线（`flow --list-reco`）**：直接列 `reco [result=]`，不复用 `--list` 的轮次视图。
  `--pid` 在解析 `reco` 时就按 `Px` 过滤（`reco` 行没有 `task_id`，不能留到后面猜）；`--task-id`
  用任务判定窗口 `ParsedLog.attempt_span` 归属：正常模式取 `span` 左界与同 task 最早
  「任务开始」事件的较小者（入口识别可能早于第一条 node-done）；仅事件模式由
  `_synthesize_steps` 夹出的实际窗口。窗口不可得时明确打印「无法归属」，不把整份日志混进来。
  每行给时间 / `Px` / `reco_id` / 节点 / 算法 / 命中或未命中 / 主指标 / 文本或详情 / `all` 与
  `filtered` 数。OCR / TemplateMatch 有 `detail.best` 时分数和文本只取 `best`；`best=null` 才从
  `detail.all` 取最高分的那一条，且分数和文本来自同一条——OCR 的 `all` 里常有同页无关的更高分文本。
  ColorMatch / FeatureMatch 用 `count`；`And` / `Or` 的嵌套 `detail` 递归输出子算法，不给顶层总分；
  `Custom` / `DirectHit` 按实际 `detail` 显示，不猜。导出行尾被裁断的 `reco` 由
  `ParseStats.reco_truncated_skipped` 在末尾提示；`--pid` 只统计本进程的裁断，不串别的进程。
  日志里一条 `reco [result=]` 都没有时（agent 进程常见，只有事件总线）回退
  `Node.Recognition.Succeeded/Failed`：只取终态，不取 `Starting` / `RecognitionNode.*`；
  `!!!OnEventNotify!!!` 与 `ctx_event_sink` 的同一次识别按 `(Px, reco_id)` 去重、优先保留
  `OnEventNotify` 版本；Custom 的 `detail.all[].detail` 为空时显示 `(空)`，不代表有实际识别内容。
- **`--task-id` 严格过滤 + 任务判定窗口**：`steps` 与事件都按 `task_id` 过滤；框架级事件
  （`Task timeout` / `invalid node id` / `node not completed`，没有 `task_id`）改用**判定窗口**归属——
  下界是本任务第一步，上界优先取**它自己的 `task end`**（任务失败后框架不再为它记东西），
  没有 `task end` 时退回"本任务最后一步之后、别的任务的第一步"。未命中聚合（`reco` 行同样没有
  `task_id`）用同一个窗口。这样一份装了多次运行的日志不会把 23:59 那趟训练的未命中画进 13:11 那趟
  维修的末轮，也不会把同一运行里后一个任务的超时画进前一个任务的图上；而"最后一步之后"的失败标记
  仍留在图上（任务失败恰恰发生在最后一步之后）。被排掉的条数会印出来。
- **任务号在各进程、以及同进程重启后都会复用，`--list-tasks` 按实例列**：MFA 每次启动都从同一个基数
  重新分配任务号（本机 `maafw.log` 里 `200000001` 同时出现在 `Px15316`（18:01）与 `Px6448`
  （20:40）两次运行下），同一进程重启后也会再用。`scan_tasks` 每次 `task start` 或
  `Tasker.Task.Starting` 建一个实例；同一时刻两种通道写的重复开始/结束按 1 秒内合并。节点终态
  同时认 `PipelineTask node done` 与事件总线 `Node.PipelineNode.Succeeded|Failed`（按
  `details.task_id` 归属），同一实例两种通道都有时只用旧式计数，不相加。先 `--list-tasks` 看清单：

  ```powershell
  python tools/drawing/cli.py flow <安装根>/debug/maafw.log --list-tasks
  # 进程      task_id  实例  步数  开始                    结束                    入口
  # Px15316  200000001     1     1  2026-10-27 18:01:14.527 2026-10-27 18:01:15.337 @mse/action
  # Px6448   200000001     1     5  2026-10-27 20:40:35.535 2026-10-27 20:40:56.080 TaskEscort
  ```

  再 `--pid Px6448 --task-id 200000001`。同一 `(Px, task_id)` 有多个实例时要加 `--from`/`--to`
  圈定其中一段，否则 `flow --task-id --pid` 仍会把几个实例混画。`--all-tasks` 会自动给同号
  各实例加独立时间窗（只到下一个同号实例开始前），`latest` 把它们当不同候选。
  `--list-tasks` 同样按 `--pid` / `--task-id` 过滤；只列有节点执行的任务，
  `MaaTaskerPostStop` 那种 0 步的停止指令与只有任务收尾事件、没有节点终态的任务不列。
  时间窗（`--from` / `--to`）切掉 `task start` 行时，入口名仍从全文按实例补回，不显示空入口。
  `cases` 也接受 `--pid`（透传给 `FlowOptions.px`），产物名会带上 `_px<进程>`：
  实测 `maafw.bak.2026.11.02-08.57.51.341.log` 里 `200000003` 同时属于 `Px12748` 与 `Px3352`，
  不给 `--pid` 是 16 步、给 `--pid Px3352` 是 9 步。
- **诊断注记**：由上面这些事实构成的注记印在图第二行，**一条一行、按类型上色**并同时打到 stderr。
  绿 = 这次用的资源版本；琥珀 = 疑似过时 / 记录被裁断；红 = agent 缺位；蓝 = 由识别记录 / 派发记录还原；
  紫 = 时间戳回跳；灰 = 其他前提。

判据都写在代码里：`round_steps()`、`compose_columns()`、`describe_empty_window()` 的文档字符串。
