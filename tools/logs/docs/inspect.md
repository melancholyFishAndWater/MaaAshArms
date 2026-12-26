# 本地日志筛选（面向 AI 调用）

入口是 `python tools/logs/cli.py inspect PATH [PATH ...]`，必须写 `inspect` 子命令，不支持在 CLI 后直接传裸路径。只读已解压目录或单份 `.log`；不解压归档、不联网、不驱动设备、不产生缓存。

`logs` 只读本地数据，不依赖 drawing 或 sentry。需要绘图时，由 drawing 消费日志规则并绘图；现有 `flow` / `cases` / `latest` / `whiteboard` 行为不变。本次职责拆分未将历史 cases 遥测编排全部迁移。

## 推荐调用顺序

1. 默认 `--view inventory`：先确认实际文件、日志内容的首尾时间、级别分布，不按轮转文件名猜内容范围。
2. `--view tasks`：列框架任务，选择源文件、进程和任务号。没有 node-done 的任务仍保留，避免漏掉初始化或投递异常。
3. `--view search`：提取原文，按任务、进程、节点、时间、级别、字面文本筛选。先用 `--contains "任务失败"` / `--contains "Traceback"`，不要只查 ERR；面板任务失败常写 INF。
4. 依据任务清单选中单份框架日志，交给 `flow --task-id ... --pid ... --list --no-telemetry` 获取结构化执行经过或绘图。

```powershell
python tools/logs/cli.py inspect D:/Downloads/logs D:/Downloads/debug
python tools/logs/cli.py inspect D:/Downloads/debug --view tasks --limit 30
python tools/logs/cli.py inspect D:/Downloads/logs --view search --contains "event_id=" --context 2
python tools/logs/cli.py inspect D:/Downloads/debug --view search --node StartUpEnterLogin --limit 10
python tools/logs/cli.py inspect D:/Downloads/debug --view search --level ERR --from "2026-11-16 19:45:00" --to "2026-11-16 20:00:00"
# 下一页；offset 是命中记录序号，不是原文行号
python tools/logs/cli.py inspect D:/Downloads/debug --view search --level ERR --limit 10 --offset 10
```

## 输出与筛选

标准输出为单个 JSON 对象：`schema_version`、`view`、`total`、`offset`、`limit`、`has_more`、`items`、`warnings`。`total` 是筛选后、分页前的条数；没有命中返回空数组和退出码 0，错误参数/不可读输入退出码 2。不要把空数组解释成任务正常。

- `inventory`：逐文件大小、行数、内容时间范围和级别分布；`formats` 统计行格式，`client` 为 `MXU` / `MFA` / `mixed` / `unknown`，`client_evidence` 给出每类身份首个明确标志及原文行号。只识别本文件，不将相邻文件身份传播过来。`install_interface` 是日志同装 `interface.json` 的当前版本与 mtime；macOS 的 MXU 日志与安装根不在一起时为 null，不能把它当成这份日志运行时的版本。
- `tasks`：逐源文件、进程和任务号列入口、起止时间、框架返回值 `framework_ret` 与 `node_done_count`。起止缺失保留空值，不补造。时间筛选按任务观测区间与查询窗口是否相交判断，节点数仍统计该文件中的完整任务记录。`source_lines` 最多列出 20 条原文定位，超出时以 `source_lines_truncated` 标记。任务索引读旧式 task-start/task-end/node-done 与事件总线 `Tasker.Task.Starting/Succeeded/Failed`；同一次开始的旧式行与事件总线行（时间差 ≤1 秒）合并为一条、不再报“重复开始”，同一 `(Px, task_id)` 跨运行复用时按多个任务实例分开列。`node_done_count` 优先用旧式 node-done 行，只有事件总线的日志按 `Node.PipelineNode.Succeeded/Failed` 的 `task_id` 统计（只取 `EventDispatcher` 的 `OnEventNotify` 那一份，不重复计数）。被导出截断到缺事件行的日志仍可能不完整，需用 search 或 flow 复核。
- `search`：每项有源文件 `path`、1 起算 `line`、时间、级别、进程、原文 `text`、截断标志 `truncated`；`--context N` 附带前后 N 行及其真实行号。上下文不是筛选命中，不应据此给当前任务归属。

`--task-id` 是数值精确匹配，不会将 7 匹配到 71；搜索仅匹配行上明确出现的任务号，不把时间范围内所有识别/agent行都归给当前任务。`--node` 按完整 token 匹配，`Gift` 不匹配 `Gift2`；它是原文定位，不承诺该行代表节点执行。`--contains` 为区分大小写的字面子串。多个筛选按“且”叠加，多次 `--level` 按“或”。

时间使用日志原本的本地时间，必须给完整日期，不做跨时区换算。分页默认 50 条；原文默认最多 2000 字符，可用 `--max-chars` 调整；截断的原文需要回到对应文件行号读取，不猜测被截掉的 JSON。

目录递归读取所有 `.log`，输入文件按稳定路径顺序、文件内按原文行序输出；不会按时间重排。传应用安装根（有 `debug/` 且同层有 `logs/`、`interface.json`、`maafw/` 或 `resource/`）时只扫 `debug/`、`logs/`、`agent/debug/`，不会把 WebView/cache 的 `.log` 当成运行日志；其它目录保持递归全部 `.log`。MXU 在 Windows/Linux 的日志目录是 `<安装根>/debug`，macOS 是 `~/Library/Application Support/MXU/debug`。若要查某一个文件，直接将该文件作为 PATH。概览不支持任务/原文筛选；任务视图不支持节点/文本/级别/上下文筛选，不支持的组合报错而非静默忽略。

## 日志格式与客户端身份

两者独立识别，不按文件名、目录名、普通正文中的 MXU/MFA 字样或版本号判断身份：

- `maafw_native`：完整原生框架头，含进程、线程、源码位置；MFA 与 MXU 都能产生，不证明 GUI 身份。
- `rust_target`：带时间和级别的日志头，紧接的模块为 `mxu`、`mxu_lib` 或其 `::` 子模块，正向判为 MXU。末尾明确 `(pid=N)` 转为统一的 `PxN`；没有 PID 的行保持空值，不继承。
- `bracketed`：方括号时间和级别。只有完整消息 `当前 MFA 进程即将退出。`（可带 `[cfg=…]`）判为 MFA；这是当前已核对的正向标志，不是所有 MFA 日志必有的标志。没有标志不等于另一客户端。
- `frontend`：`日期 时间 INFO [App] 正文` 等前端格式；提取时间与等级，但这种通用格式不能单独证明 MXU。
- `agent_capture`：`日期 时间 [stdout/stderr] 正文`；提取时间和 `channel`，正文开头明确的 `trace:` / `debug:` / `info:` / `success:` / `warn:` / `warning:` / `err:` / `error:` / `critical:` / `fatal:` 才填写 `level`，stderr 本身不等于 ERROR。不能从文件名提取 PID 或推断客户端。
- `agent_file`：`日期 时间,毫秒 | LEVEL | logger | 正文`，即 `agent/shared/agentlog.py` 写出的 `agent.log` 文本格式；提取时间与等级，`pid` / `client` 保持空值。续行仍继承时间、不继承等级。
- `unknown`：未识别的行；沿用已有多行日志规则，只继承前一条时间，不继承级别、PID、格式或客户端身份。非法日期不继承旧时间。

`search` 新增 `format`、`client`、`channel`；`client` 是该行的明确标志，无标志时为 null，不复制文件级结论。`level` 保留生产者写法并转大写，例如原生 `INF` 和前端 `INFO` 不合并，按需分别传两次 `--level`。这些是 schema_version=1 的增量字段。

任务索引只消费完整原生框架头下的事件；前端或 stdout 中转述的 task-start 不会创建任务。新增格式不修改绘图使用的原生正则，也不把客户端消息伪造成节点。

## 证据边界

- 同一任务跨轮转文件的记录分别保留；不把源文件间重复的任务号自动合并。PID 也可能被操作系统复用，跨文件合并前仍需核验运行身份。
- `framework_ret=true` 只是框架返回，不等于业务完成；停止任务也可能返回 true。业务结论还要核对面板停止记录、完成节点与截图。
- Node 事件、底层 reco 记录与 agent 转发可能是同一次操作的多份记录。搜索的 `total` 是原文命中行数，不是识别次数或失败次数；任务的节点数只统计现有解析器定义的 node-done 行。
- 面板日志通常没有原生任务号，按 `--task-id` 搜不到它是正常的。应另用文本和时间检索，并保留它自己的来源；时间相近不构成身份确认。
- 本工具帮助定位日志，不代替绘图器的任务窗口、候选表、识别去重或终止失败判断。证据包是否属于同一运行，继续按 [本地辅助的身份核验](../../drawing/docs/packs.md#本地-release-辅助默认开) 处理。
