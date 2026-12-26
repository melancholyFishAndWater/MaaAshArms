# 统计口径与数据形状

README 只讲怎么用；本文件是**口径与数据形状**：数字怎么算出来的、Sentry 那边有哪些字段、
工件长什么样、`config.json` 每个字段干什么。要改分析逻辑先读这份。

## 统计口径

四块数据口径不同，不能混成一个「失败率」来读。

1. **所有计数按唯一 trace 去重**（Sentry 侧 `count_unique(trace)`）：一次运行内同一事件触发多次不重复计数。
2. **任务失败率** = `internal_error` 的 trace 数 / 总 trace 数。这是最接近「这个任务失败概率」的口径。
   附 Wilson 95% 置信区间；样本数少于 `min_samples`（默认 20）时标 `样本不足 n=N`，不给区间。
3. **失败节点标记**：只在失败时上报的内部 span（如 `HomeFlag`、`BaseReturnHome`）与系统级失败
   （控制器初始化失败、连接失败等）。它们没有成功样本，**只计触发次数，不参与失败率计算**；
   混进失败率排名会得出错误结论。真实任务在某一版本恰好 100% 失败时仍按 interface.json 的任务表
   或其它版本有过 `ok` / `cancelled` 判定为任务，不降级成失败节点标记。
4. **运行失败率**：umbrella span（`mfa.task_run` / `maafwapp.task_run` / `mxu.task_run`）的失败占比，即「一次完整运行失败的概率」。
   按 release 原文分组显示，因为同一资源版本下可能有多条渠道 release。
5. **环比用百分点 Δpp**：格式 `10.0% (+7.5pp)` 表示相对更早一个版本上升 7.5 个百分点。
   **先看样本量**：`--min-latest-runs` 门槛以下的任务不进大表，进了表的也可能标着「样本不足」——
   榜单末尾个位数样本的 `+33pp` 是噪声，不是回归。这正是要显示 Wilson 区间的原因。
6. **时间窗口上限约 30 天**：`sentry explore` 对超过 30 天的窗口不再做真实聚合，只返回截断样本
   （不同 `--period` 拿到相同结果），此时**绝对计数不可用**。`--period` 超过 30 天时工具会向 stderr 警告一次。

`task-failure` 与 `task-trend` 都有两个覆盖 `config.json` 的门槛开关，用来现场调松紧：

| 开关 | 覆盖 | 什么时候用 |
| --- | --- | --- |
| `--min-users N` | `min_release_unique_users` | 自动选版本时把口径调严（只看有足够装机量的版本） |
| `--min-samples N` | `min_samples` | 想让更多行显示 Wilson 区间，或反过来把噪声全标成「样本不足」 |

```bash
# 只把样本量 ≥ 60 的行当可靠结论看
python -m tools.sentry.cli task-failure --min-samples 60
```

## 数据源与字段映射

MFA（MFAAvalonia）、MaaFwApp 与 MXU 的 span 形状一致，只是前缀不同：

| span | 含义 | 关键列 |
| --- | --- | --- |
| `mfa.task_run` / `maafwapp.task_run` / `mxu.task_run` | 一次完整运行的根 span（op 分别是 `mfa.run` / `maafwapp.run` / `mxu.run`） | `release` |
| `mfa.task` / `maafwapp.task` / `mxu.task` | 单个顶层任务，description = `interface.json` 里的任务 **`name`**（如 `Train`；**不是**面板上的 `label` 如 `武装押运`） | `span.description`、`span.status`（`ok` / `internal_error` / `cancelled`） |
| `mfa.node` / `maafwapp.node` / `mxu.node` | 失败节点标记，只在失败时上报 | `span.description` |

`config.json` 的 `ignored_prefixes: ["mfa.", "maafwapp.", "mxu."]` 把各客户端的
`*.task_run` 与 `*.node` 从任务表里排掉，任务表只留 `*.task`；任务 label 不以这些前缀开头，
不会误伤。`task_run_spans` 同步列出三个 umbrella span，`fetch` 的运行量查询才不会漏客户端。

**任务筛选认三种写法**：`--task Train`（遥测里的 `name`）、`--task 武装押运`（面板 `label`）、
`--task TaskTrain`（`entry`）等价，由 `report_common.task_alias_map()` 从 `assets/interface.json`
翻成 `name` 再查（`task-trend` 的查询过滤与行过滤都走它）。不翻就是整列「暂无样本」——
2026-11-12 实测 `--task 武装押运 --versions 15` 全部 0，翻完 beta.65 是 11 次、beta.71 是 6 次。

**实时查询的行会换成中性字段名**（`span.description` → `description`、`span.status` → `status`、
`count_unique(trace)` → `_count`），与 `fetch` 工件的行同形：分析函数只认中性名，喂原始键会让
任务表整片空（`report_common.explore()`）。

**`failure.node` / `failure.stage` 拿不到**：它们只作为 Sentry Issue 事件的 tag 存在，在 spans 上恒为空。
需要看「失败卡在哪个节点」时走 Issue 通道：

```bash
sentry issue list 5e4d413b64a7/python --period 7d --limit 30 --sort freq \
    --json --fields shortId,title,count,userCount,firstSeen,lastSeen
sentry issue view <SHORT-ID>
```

其他可用维度：`release`、`environment`、`os.name`、`user.id`（匿名机器码 SHA256）、
`count_unique(user)`、`count_unique(trace)`。

## 遥测工件格式

`fetch` 落盘的 JSON 是自描述的，schema 版本写在 `schema` 字段里：

```json
{
  "schema": 1,
  "generated_at": "2026-10-14T09:00:00Z",
  "target": "5e4d413b64a7/python",
  "period": "7d",
  "measurements": {
    "task_status": {
      "fields": ["span.description", "span.status", "release", "count_unique(trace)"],
      "query": "",
      "sort": "-count_unique(trace)",
      "rows": [
        {
          "description": "训练所",
          "status": "ok",
          "release": "MFA@v2.16.1+MaaAshArms@v1.0.0-beta.38",
          "_count": 41
        }
      ]
    }
  }
}
```

落盘时 Sentry 的字段名会换成中性名（`span.description` → `description`、
`count_unique(trace)` → `_count`、`count_unique(user)` → `_count_user`、`os.name` → `os_name`），
所以读回时不依赖 Sentry 的字段拼写。默认路径 `temp/telemetry/<project>-<period>-<UTC时间戳>.json`；
`temp/` 已被 `.gitignore` 忽略，工件不会入库。

`--preset` 决定拉哪些 measurement：

| preset | measurement | 供哪个命令离线使用 |
| --- | --- | --- |
| `task-failure` | `task_total`、`task_status`、`release_users`、`run_total`、`run_failed`、`runtime_os`、`runtime_env` | `task-failure`、`context` |
| `task-trend` | `task_total`、`task_status`、`release_users` | `task-trend` |
| `context` | `runtime_os`、`runtime_env` | `context` |
| `all`（默认） | 以上全部 | 全部 |

## `config.json` 字段

`tools/sentry/config.json`，换项目只改这个文件：

| 字段 | 说明 |
| --- | --- |
| `target` | Sentry 的 `<org>/<project>`。当前 `5e4d413b64a7/python` |
| `project_prefix` | 项目名，用于自动构造 release 正则（本仓库配了 `release_pattern`，此项仅作提示） |
| `release_pattern` | 自定义 release 正则，**必须恰好 5 个捕获组**（major, minor, patch, prerelease, prerelease_number）。刻意不带 `^`/`$` 锚点 |
| `task_run_spans` | umbrella span 名称，当前 `["mfa.task_run", "maafwapp.task_run", "mxu.task_run"]` |
| `ignored_prefixes` | 任务表里忽略的 span 前缀，当前 `["mfa.", "maafwapp.", "mxu."]` |
| `ignored_suffixes` | 任务表里忽略的 span 后缀，当前 `[".task_run"]` |
| `ignored_descriptions` | 按描述名忽略的 span，当前 `["connection_failed","controller_initialization_failed"]` |
| `system_labels` | 系统级/框架内部 span 描述 → 可读标签（`{原名: 显示名}`）。当前排掉 `连接`/`开始前脚本`/`性能基准`/`结束后脚本` |
| `min_release_unique_users` | 认定一个版本「有足够用户」的最低独立用户数，当前 1（真实装机量小） |
| `min_samples` | 展示失败率与区间所需的最低样本数，当前 10（真实每任务 7–17 次） |

## `speed` 的设计

### 每日跳过与完整执行

默认 `--population completed` 只统计聚合前已明确分类为完整执行的组。每行可带 `execution_class`：
`completed` / `daily_skipped` / `failed` / `aborted`；缺失或其他值归为 `unknown`。
这是分析工件的输入契约，**不是声称 MFA 当前会上报该字段**。目前已有任务级耗时聚合未带该分类，
默认会列入 `excluded_groups`，完整执行表为空是正常结果，不代表没有运行。

分类必须来自同一次任务的明确门控命中、完成、失败或中止证据，不能按耗时阈值、日期、
`span.status:ok`、`DailyUpdate` 节点名出现或另一任务的“今日已执行过”消息猜测。
本机 agent 的每日门控在命中时回显“今日已执行过”，但任务级 avg/p50/p95 工件没有该逐次关联，
不能据此恢复历史聚合。未来分类必须先关联任务身份，再分别聚合；不得直接给旧工件批量补 `completed`。

`daily_skipped`、`failed`、`aborted`、`unknown` 的任务、版本和原组样本数单列，不参与完整执行的均值与分位数。
审计表范围是输入中匹配 `--task` 的全部版本，不受 `--last` 限制；count 是各聚合组原值，不能跨组相加当去重人数或运行数。
同任务同版本出现多个入选聚合组时直接报错，不能平均分位数或让后一行覆盖前一行。完全重复的返回行只保留一次；全部字段必须一致，仅三个耗时字段允许 `rel_tol=1e-12`、`abs_tol=1e-9` 的浮点序列化误差，计数不相加，JSON 的 `duplicate_rows_removed` 记录去重数。计数、类别或其他字段不同仍视为冲突。

不同原始 Release 若映射到相同资源短标签，使用完整 Release 区分 GUI 版本与 CI 后缀；不合并分位数。JSON 的每格保留 `release`，`release_axis` 给出版本轴映射。`--last 0` 展示输入中的全部版本；版本多于 12 个时图表自动增宽为两列，并在图内列出 `R01…` 到完整 Release 的对应表，无须临时脚本。

历史工件可用 `--population all` 查看原始调度耗时，报告与图会注明可能含跳过。
未明确分类为完整执行的两版，即使样本量很大也只给“证据不足”，不判性能改善。
各任务 p50/均值不得相加声称是整套任务的实测完整轮时间；完整轮统计还需要共同运行身份与预期任务集合，当前此报告不计算。

### AI 分块文本

给 AI 的结果默认不打印整张表：`--out-dir DIR` 写 `summary.txt`（口径、范围、任务块索引）、
`versions.txt`（`R01…` → 完整 Release）、`tasks/NN_<任务>.txt`（单任务序列）、
`chart-data.csv`（折线图数据：task, axis, release, p50_seconds, count, plotted）与 `compares.txt`（有对比时）。
`--format ai` 只把约 1 KB 摘要写到 stdout，详细数据按任务分块读取，避免上下文被整表占满；
未给 `--out-dir` 时默认写 `temp/speed/<输入名>.ai/`。`--chart PATH` 未给 `--out-dir` 时自动写
`PATH` 去掉扩展名后的 `.ai/` 目录，stdout 只留图路径与分块目录。`chart-data.csv` 只列图上实际
绘制的任务；`plotted=0` 的点是样本不足未画出的缺口，保留原因。

下面的现有取数命令只能得到**未分类调度耗时**；查看时须加 `--population all`。

`speed` 读 `fetch` 取回的耗时聚合（`--field "p50(span.duration)"` / `p95` / `avg`），把
「任务 × 版本」这个二维矩阵变成可读的表，并支持**两版对比**与 **small multiples 图**。

取数命令（一次性联网；四个条件缺一不可，少一个口径就变了）：

```bash
python -m tools.sentry.cli fetch --name task_speed_op --period 30d \
    --query "span.op:mfa.task span.status:ok span.duration:<1800000" \
    --field span.description --field release \
    --field "count_unique(trace)" \
    --field "p50(span.duration)" --field "p95(span.duration)" --field "avg(span.duration)" \
    -o temp/speed/task_speed_op.json
```

- `--period 30d`：默认 7d 只覆盖最近 9 个版本，`--last 8` 之外的历史不在工件里；
- `span.op:mfa.task`：否则 55 个内部节点 span（TaskGift / TrainEnsureHome…）混进任务表；
- `span.status:ok`：`mfa.task` 的 `internal_error` 是毫秒级"快速失败"，混进 p50 会把正常耗时压低；
- `span.duration:<1800000`：排除"挂着不动几小时再继续"的运行（见 `pitfalls.md` 的 `avg`）。

MXU 的同一查询把 `span.op:mfa.task` 换成 `span.op:mxu.task`（MaaFwApp 换成
`span.op:maafwapp.task`）；任务表过滤与 `ignored_prefixes` 已按客户端统一。

三个关键设计，每条都对应一个实测事实（数据来自 30 天窗口、按上面的命令取到的 588 行 / 39 个版本，
去掉系统伪任务后 25 个业务任务共 434 个格子）：

1. **样本量门槛**（`--min-count`，默认 2）。p50 在 `n=1` 时没有稳定含义——实测 `Training`
   相邻版本的 p50 波动中位数 **95.4%**、最大 11737%，且 **61.5% 的格子是 n=1**。低于门槛的
   版本**显示 `n=N` 而不是耗时**，图上留白不连线。门槛是参数：用户量上来后调高即可。
2. **窗口截断**（`--last`，默认 8）。全量 434 行没人读；最近 8 版是实测里还能看到一些达标
   数据的窗口。版本按**版本号**排序（不是字典序，`beta.9` 不会排到 `beta.10` 后面），
   跳号版本（`beta.49` 之后没有 `beta.48`）保持在其位置。
3. **重构对比**（`--compare A..B`）输出 p50 比值与四种判定：**改善 / 变慢 / 噪声内 / 证据不足**。
   判定要**两侧都达到 `--compare-min-count`（默认 3）**才给方向——实测 `Gift` 从 128.4s 到
   801ms（0.01x）看着快了 160 倍，但两侧只有 n=4 / n=3，更可能是那几趟跑的不是同一关卡。
   把"证据不足"和"噪声内"分开是有出处的：FrontierRefactor 那篇基准里，1080 次重构有
   **21.9% 的"提升"其实落在测量噪声内**、19.3% 是真的变慢，两者必须分开报。

表格底部会报**样本密度**（`36/250 个格子达到 n≥2`）——当前装机量下样本极稀，这个数不写出来，
读者会以为空格是"没有这个版本"。

图用 **small multiples**（每任务一格、共享 x 轴）而不是一张多序列折线图：25 条序列塞进一张图
没人能读出单条曲线，这是业界处理多序列的标准做法（trellising）。只画**有 ≥2 个达标点**的任务，
按点数降序排；每格独立 y 轴，左侧标注“耗时（秒）”与最小/中间/最大刻度，点旁数值也统一为秒。横轴只显示资源版本，每格标首/中/末版本，缺失或样本不足处不连线；底部不再放耗时极值。`v1.0.0-` 前缀在轴上省略。

> `speed` 的判定阈值（`--min-count` / `--compare-min-count` / `--noise-factor`）都是参数，
> **为用户量增长留了余地**：样本上来后把门槛调高、噪声阈值收紧到 1.1，报告结构不用改。
> 耗时阈值刻意**不读 `config.json`**——速度与失败率的口径不同（前者跟平台噪声，后者跟业务）。
