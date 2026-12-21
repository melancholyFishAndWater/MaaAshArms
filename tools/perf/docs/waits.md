# `waits` 的口径与边界

`waits` 从真实 `maafw.log` 审计两类等待：`*_wait_freezes`（等画面静止）与
`pre_delay` / `post_delay` / `repeat_delay`（纯 sleep）。它只输出建议与证据，
**不改 `assets/resource/pipeline/**/*.json`、不改 `interface.json`、不写 `debug/`**。

用法与参数见 [`../README.md`](../README.md) 的「等待审计：`waits`」一节。
不给日志时默认扫本地 release（`D:/MaaAshArms/debug`）与 AUTO-MAS 托管
（`D:/AUTO-MAS/data/mfw/*/debug`）；两处都没有 `maafw*.log` 才报错，提示用 `--logs`
明确指定。位置参数是 pipeline JSON（可通配）或节点名，用来收窄统计范围。

## 1. 数据源

| 日志行 | 取什么 | 归属方式 |
| --- | --- | --- |
| `Node.WaitFreezes.Starting` / `.Succeeded` / `.Failed` | `name` / `phase` / `param` / `roi` / `elapsed` / `reco_ids` / `wf_id` | 按 `(Px, wf_id)` 配对窗口 |
| `TemplateComparator::analyze` | `draw_name`、`all_results_`、`best_result_`、`cost` | 按 `(Px, Tx)` 落到当前打开的窗口 |
| `TaskBase::sleep` | 毫秒数 | 按同线程状态机归到 `pre_delay` / `post_delay` / `repeat_delay` |
| `Node.NextList.*` / `Node.Recognition.*` | 候选表、首次命中、命中前失败 | 窗口结束后同一线程的第一次 `next` 评估 |

默认日志发现只收这两个安装位置的 `debug/` 顶层 `maafw*.log`（AUTO-MAS 会枚举
`data/mfw/*/debug` 下的实例）；工作区 `debug/` 不在默认范围，调试态日志用 `--logs debug/` 传。

只认 EventDispatcher 的 `!!!OnEventNotify!!!` 行：

- `ctx_event_sink` 是同一事件的第二份记录（`AgentClient.cpp`），计入会翻倍；
- `debug/agent/maafw.log` 是主日志的镜像；传目录时 `discover` 只收顶层
  `maafw*.log`，显式传进 agent 目录的文件会被跳过并在 `warnings` 里说明；
- 跨文件不按 `wf_id` 合并；`(Px, task_id, wf_id, 起始时刻)` 完全相同的窗口视为重复。

`time <= 0` 的等待不生成 `wf_id`、不发事件（`ActionHelper.cpp` 直接 `return true`），
所以「没有 WaitFreezes 事件」不能推断「没有配置等待」。`phase=context` 与 `name` 为空
的事件来自 `Context.wait_freezes`，不是节点配置，跳过并记数。

`Node.WaitFreezes.Failed` 是「未收敛 / 超时」：`TaskBase::wait_freezes` 丢弃返回值，
动作与后续 `next` 照走，**不是节点失败**。报告里的「失败窗口」都指这个。

## 2. 逐帧 score 与 `settle`

`wait_freezes` 的比较对象是「当前帧」与「最近一次检测到变化的帧」，不是相邻帧。
`TemplateComparator::analyze` 的 `best_result_`：

- 非空 → 这一帧与参照帧相同，画面在这一段没有变化；
- `null` → 检测到变化，`pre_image_clock` 会重置到这一帧。

据此定义（都在 `logs.derive_samples`）：

- `last_change_ms`：最后一次变化的采样相对窗口起点的位置；一次变化都没有时为 0；
- `settle_ms`：最后一次变化之后、第一次判定「不变」的采样与它的间隔。成功窗口才有；
- 采样间隔 `rate = min(param.rate_limit, param.time)`（`ActionHelper.cpp`），退出落在
  `last_change + time` 到 `+ time + rate` 之间；所以 `settle` 是日志能证明的
  **最短已稳定时长**，不是动画的真实结束时刻（真实结束在最后一次变化之前一点点）。
- **只有 1 个采样的窗口不参与 `settle` 与「静止」统计**：单帧只能证明采样那一刻与参照帧
  相同，分不清「一直静止」与「两次采样之间变过又变回来」。一个组里没有任何 ≥2 采样的
  成功窗口时输出 `insufficient`，并给出事件级粗档。

推荐 `time` 取 `settle` 的 p50–p90，向下取整到 100 ms，p90 那一端再减 100 ms
（退出判据是严格大于，且采样有抖动）。判「该不该降」用的是原始 `settle_p90 + 200 ms`，
不是取整后的建议值。`rate_limit` 只在降低后小于 `rate` 时给提示：
`rate = min(rate_limit, time)` 会跟着 `time` 一起降，改 `time` 不需要同步改 `rate_limit`。

## 3. 推荐规则

分组键是 `(节点, phase, 事件里的 param.time)`。同一个节点跨日志 `time` 不同
（版本漂移）时不混算，各自出结论；`--min-samples` 数的是窗口数（delay 是睡眠条数）。

| `verdict` | 条件 | 给什么 |
| --- | --- | --- |
| `insufficient` | 窗口 / 睡眠样本 < `--min-samples` | 只给样本数，不给数值 |
| `insufficient` | 有窗口但一份逐帧 score 都没有（`save_draw` 未开） | 事件级粗档：疑似空转 / 有变化 / 超时 |
| `insufficient` | 成功窗口全都只有 1 个采样 | 单帧不能证明整段静止（见 §2） |
| `remove` | 全部窗口失败且低分样本占比 < 50% | 画面持续变化，加 `time` 不会收敛 |
| `remove` | ≥2 采样的成功窗口里 ≥90% 从首帧到结束没有检测到变化，且没有超时窗口 | 窗口内纯空转；建议 A/B 删除 |
| `fix_target` | 全部窗口失败且 ≥50% 采样是「有候选但低于 threshold」 | 先查 ROI / target / 遮挡 / threshold |
| `lower` | `time > settle_p90 + 200 ms` | `time = settle p50–p90`，附预估节省 |
| `raise` | `time + 200 ms < settle_p50` | `time` 可能短于画面的稳定过程 |
| `keep` | 其余 | 当前 `time` 与观察到的稳定间隔相当 |
| `drop_delay` | 同节点同时有 `*_wait_freezes` 与 > 默认值的 `post_delay` / `pre_delay` | 先删显式 delay（回到 200 ms），保留等待 |

没有 `action` 的探针（`Probe` / `Branch` / `[end]` 节点）**按同样的证据规则判断**：`action`
缺失只写进理由（等待不影响动作、只延后下一轮派发），不直接判 `remove`。例如
`BaseProbeBlackPage` 的 ROI 在 11 个窗口里有 17% 的采样仍在变化、`settle` 约 1.1 s，
工具给的是 `time` 偏长的 `lower`，不是「没有 action 所以删掉」。只有探针的窗口全部显示
ROI 从不变时，才判「这段等待等价于固定延时」，并给出改用 `post_delay` / 上游 `rate_limit`
的方向。

delay 项的规则：

- 节点没有 `action`：`drop_delay`（探针改画面靠不上，延迟只降低轮询频率，限速应写上游）；
- 节点有 `wait_freezes`：`drop_delay`（两套等待重复）；
- 其余：`keep`，理由固定写「日志只能证明睡眠实际发生，不能证明删掉后下一步仍命中」。
  这类缩减必须在真机上做 A/B，工具不给数值。

当前配置是默认值（或没有这个字段）、日志却实际睡了另一个数（> 500 ms 偏差）时，只输出
`insufficient` 并标 `config_mismatch`：说明运行版本或 `pipeline_override` 与工作区不同，
看不出它是不是显式配置，不给建议。

当前配置是显式值（> 默认 200 ms）、日志却实际睡默认值附近时同样只报 `insufficient`：
先确认运行版本，再谈删减；避免把「日志里的旧版本已经是 200 ms」误读成「现在该删 3000」。

`needs_ab`：除 `keep` / `insufficient` 外的结论都是 `true`。日志只能说明「当前等待
够不够 / 有没有空转」，不能证明更短的 delay 安全。

置信度：

| 级别 | 条件 |
| --- | --- |
| `high` | ≥10 个窗口且 ≥30 次采样，且配置对得上 |
| `medium` | ≥5 个窗口且 ≥5 次采样 |
| `low` | 其余，或 `config_mismatch` / 节点不在当前 pipeline |
| `none` | 样本不足 |

`config_mismatch`：事件里的 `param.time` 与当前 pipeline 该节点同 phase 的 `time` 不同，
或当前配置里没有这个 phase 的等待。日志只带 `time` / `rate_limit` / `threshold` /
`timeout` / `method`，不带 `target` / `target_offset`，所以**纯数字与 object 只能从配置判断**，
也不能判断 `threshold` 是显式配置还是默认值。

## 4. 配置读取

`config.load_pipeline(root)` 递归读 `root/**/*.json`（JSONC 去注释后解析），按 MaaFW v5.15
的默认值补齐：

- `pre_delay` / `post_delay` = 200、`repeat_delay` = 0、`repeat` = 1；
- 等待：`rate_limit` = 1000、`threshold` = 0.95、`timeout` = 20000、`target` = `Self`；
- **object 缺 `time` 时取 0**（`PipelineParser::parse_wait_freezes_value` 的实际行为，
  不是 schema / 文档写的 1）；数字形态的 `time` 就是数字本身；
- `timeout: -1` 原样保留 = 无限等待。

不读 `assets/resource/default_pipeline.json`：它当前只覆盖了 `rate_limit`，且会随运行版本变；
硬编码默认值让同一份日志在不同工作区下可比较。

## 5. 已知边界

1. **delay 不能只靠日志证明**：`TaskBase::sleep` 能证明睡眠发生了，不能证明删掉后下一步
   仍命中。所有 delay 缩减只给方向，不给数值。
2. **`settle` 的分辨率受 `rate` 限制**：`rate` 越大，`settle` 越粗（误差一个采样周期）；
   这也是推荐区间取 p50–p90 而不是单值的原因。
3. **目标候选的命中延迟包含识别耗时**：`target_first_hit_ms` 是「等待结束 → 该候选
   `Node.Recognition.Succeeded`」的墙钟，OCR / Custom 自身慢时这个数会偏大；它只用于
   「命中前失败数」这一条证据，不参与 `time` 推荐。
4. **没有 `vision/` 不判断语义**：稳定但分数低可能是弹窗、遮挡、错误页，也可能是循环动画；
   工具只能说「未收敛」或「有候选但低于 threshold」。
5. **多进程 / 截断**：`Px` 区分进程，`(Px, wf_id)` 配对；日志尾部没等到终态的窗口计入
   `unclosed`，不参与统计。
6. **流式解析**：逐行读、四类关键字预筛，不把整份日志载入内存；13 份 237 MB 的样本
   仍按单进程流式处理。
7. **sleep 归属**：按同线程的 `Node.Recognition.Succeeded` → `Node.Action.Starting` →
   `Node.Action.Succeeded/Failed` → `PipelineTask node done` 状态机。动作块内没有别的
   `TaskBase::sleep`，所以动作块里的 sleep 只能是 `repeat_delay`；归属不了的在
   `warnings` 里报条数与毫秒数，标 `null`。
8. **agent 镜像**：`debug/agent/maafw.log` 里的同一事件会被跳过；如果显式把镜像日志当
   独立样本传进来，结果会重复。
9. **嵌套动作**：自定义动作里 `Context.run_action` / `run_task` 会发 `Node.ActionNode.*`
   与 `name` 为空的 `Node.Action.Starting/Succeeded`（`ActionTask` 不是 `PipelineTask`）。
   空名事件沿用当前节点、不覆盖节点名；`Node.ActionNode.*` 用栈保存/恢复外层状态，
   这样内层动作的 `pre_delay` / `post_delay` 不会记到外层节点头上。
10. **产物路径**：`--json` / `--md` / `--csv` 落在 `debug/` 下或与任一输入日志同路径时
    直接报错退出（退出码 2），防止把刚读的日志截断。

## 6. 产物

- 终端摘要：日志/窗口/采样数、按预估节省排序的建议表、样本不足数、警告；
- `--json`：顶层 `schema_version` / `algo_version` / `files` / `summary` / `nodes` /
  `warnings`；每个节点含 `recommendation`（`verdict` / `needs_ab` / `time_lo_ms` /
  `time_hi_ms` / `delay_ms` / `reasons`）、`confidence`、`evidence`（`file` / `line` /
  `task_id` / `wf_id` / `elapsed` / `settle_ms` / `samples` / `target_fails` /
  `target_first_hit_ms` / `target_first_fail_ms`）；
- `--md`：概览、推荐表、节点明细、证据表、异常与边界；
- `--csv`：一行一个 `node × phase`，列见 `report.CSV_COLUMNS`。

`--json` / `--md` / `--csv` 只写用户显式给的路径；父目录会建出来。不写 `debug/`，
也不允许与输入日志同路径。

## 7. 自检

`python tools/perf/cli.py waits --selftest` 是纯逻辑断言（不读真实日志、不碰 git）：
数字/object 归一化、默认值、采样聚合（`last_change` / `settle` / 低分）、比较器行拆分、
目标候选排除自环与兜底、推荐分档、置信度分档、位置参数分类与 pipeline JSON 匹配、
CSV / JSON 形态。
