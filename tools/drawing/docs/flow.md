# tools/drawing 程序流程

## 总流程

```mermaid
flowchart TD
    A[启动 tools/drawing/cli.py] --> B{子命令}
    B -->|flow| F1[解析 FlowOptions]
    F1 --> F2[遥测注解与默认图片目录]
    F2 --> F3{增量命中?}
    F3 -->|是| F4[返回 skipped FlowResult]
    F3 -->|否| F5[parse_log]
    F5 --> F6[round_steps / compose_columns / build_notes]
    F6 --> F7[draw_flow 贴图/画框/连线]
    F7 --> F8[临时 PNG + os.replace]
    F8 --> F9[输出 FlowResult]
    B -->|cases| C1[解析 case/bulk/version/local-release 参数]
    C1 --> C1b{--clean-flow?}
    C1b -->|是| C1c[显式清空旧绘图产物] --> C2
    C1b -->|否| C2[加载遥测并筛选 issue]
    C2 --> C3[定位 task/日志/证据包]
    C3 --> C4[统一调用 render_flow]
    C4 --> C5{绘制成功?}
    C5 -->|否| C6[退概览卡并计失败]
    C5 -->|是| C7[manifest 增量记录]
    C6 --> C8[现场图按失败时刻导出]
    C7 --> C8
    C8 --> C9[按 issue/origin 清理]
    C9 --> C10{默认目录且可对账?}
    C10 -->|是| C11[按本轮保留集合对账清理并同步 manifest]
    C10 -->|否| C12[保存 manifest]
    C11 --> C12
    B -->|latest| L1[扫本地当前与轮转日志] --> L2[按任务名/失败状态选最近一次]
    L2 --> L3[run_case 渲染] --> L4[复制现场图并保存 manifest]
    L4 --> L4b{默认目录且全部成功?}
    L4b -->|是| L4c[按本轮保留集合对账清理并再次保存 manifest]
    L4b -->|否| L5[结束]
    B -->|whiteboard| W1[扫描图片和引用] --> W2[转换并校验] --> W3[原子替换引用] --> W4[check/dry-run/错误码]
```

## 入口与分发

`tools/drawing/cli.py` 只负责 `flow`、`cases`、`latest`、`whiteboard` 的命令派发和延迟
导入。`flow_from_log.py` 与 `flow_cases.py` 是兼容入口包装；核心实现分别在
`lib/flowlog/` 与 `lib/cases/`。

## flow

1. 参数层：`flowlog/cli.py` 解析日志、时间窗、task/pid、vision/on_error、版面、
   遥测和输出参数；默认从日志同级目录取 `vision/` 与 `on_error/`。
2. 遥测层：`apply_telemetry()` 调用 `telemetry_index.annotate()`；只把可用的高
   置信匹配或显式 issue 写入命名、release 基线和图上注记；失败不阻止绘图。
3. 输入层：`render_flow()` 归一化日志和图片证据；输入、选项、代码摘要和旧图
   一致时直接返回 skipped。
4. 解析层：`parse_log()` 读取时间戳、Node.NextList、识别/动作、节点完成、任务结束、
   超时和失败；建立派发者、父节点、候选表、任务范围和失败事件。
5. 版面层：`round_steps()` 折叠连续步骤、分轮；`compose_columns()` 计算列和重复
   轮合并；`build_notes()` 生成诊断提示。
6. 绘制层：`draw_flow()` 建立 Vision/OnError 索引，贴缩略图，计算框、端口、连线、
   父节点分组、角标和图例；写临时 PNG 后 `os.replace()`。
7. 输出层：使用默认目录 `temp/flow`（没给 `--out` / `--outdir`，或 `--outdir` 就指向它）时，
   画完图并复制现场图后按本轮对账：保留本轮输入、本轮产物（含同 stem 旧现场图）、
   `images/` 里本轮确认的图；旧绘图移到 `temp/flow-cache/`，按轨迹移回复用。删除无关 `.log`、未知文件与子目录（`flow` 不用
   manifest，旧 `manifest.json` 按无关文件删；删不掉只警告）。渲染抛错时不清理。显式 `--out` 或
   别的 `--outdir` 不清空（`--outdir` 仍指向 `temp/flow` 就按默认目录处理）；输入就是或包含
   输出目录时整次跳过清理。随后返回 `FlowResult`，输出步骤/框/轮次/尺寸和注记；`--list`
   只输出解析结果。

## cases

1. 解析 `--case`、`--telemetry-bulk`、版本筛选、证据目录、本地 release 和清理开关。
   默认目录不在绘制前清空；`--clean-flow` 可显式先清绘图产物再画（默认或自定义目录都可用）。
2. 加载或刷新遥测库，按版本筛卡；批量场景从 evidence case 定位 task、终态派发者
   和可用日志。
3. 每个 job 可用本地 release 内容对账替换证据日志；调用统一 `render_flow()`，用
   manifest 分步摘要判定增量；失败继续计数，必要时退概览卡。
4. 现场图按这次日志里的失败事件取锚点，证据包优先，日志包兜底；复制到
   `<outdir>/images/`，sha 相同不重写。
5. 批量结束按 issue、`origin`、failed_issues 和本轮集合清理 PNG/Mermaid/现场图；
   单包 `origin=case` 在 issue 仍存在时不删除（自定义目录规则）。
6. 默认目录且可对账（非预览、非 `--no-prune`；bulk 空 cards、非 bulk 有失败或本轮无产物时跳过，
   输入覆盖输出目录时也跳过）时，
   按本轮保留集合（`kept`、失败 issue 旧图、对应 `.mmd` 与现场图、输入路径）对账清理并同步
   manifest；自定义目录不清、不 reconcile。
7. 保存 schema 2 manifest 和统计；只有失败且没有任何成功绘制时返回 1。

## latest

1. `discover_logs()` 展开安装根 / `debug/` / 单份日志；没给路径时检查已知本地根，
   并按日志 mtime 与任务开始时间过滤 `--days`。
   使用默认输出目录 `temp/flow` 时不在绘制前清空；`--list` 预览不画也不清理。
2. `collect_candidates()` 用 `scan_tasks()` 取任务，读 `task end ret=false` /
   `Tasker.Task.Failed`；没有任务收尾时用任务窗口内的 `on_error/` 抓图时刻兜底。
3. `task_matches()` 按 `interface.json` 的 label / name / entry 匹配 `--task`；
   `pick_candidates()` 选最近一次、最近一次失败，或同一 `Px` 的整条任务链。
4. 每个任务走 `cases.runner.run_case()`（与 `cases` 同一渲染与 manifest），
   本次实际贴上的现场图复制到 `<outdir>/images/`。
5. 全部候选成功且走默认目录时，按本轮保留集合对账清理（保留本轮产物、输入与同 stem 旧现场图）
   并再次保存 manifest；有失败时跳过清理并保留旧内容。

## whiteboard

扫描 root/dir 下图片和 canvas/markdown 引用；按目标格式转换并校验非空、可打开，
再原子替换引用。`--check` 只检查，`--dry-run` 不写文件；错误返回 1。

## 不可改变的契约

- `flow_from_log`、`flow_cases` 的公共 re-export、`FlowOptions`、`FlowResult`、
  `render_flow`、`parse_log` 及外部 selftest/import 名保持不变。
- FlowOptions 默认值、manifest schema 2、分步 trace 阶段和 `RENDERER_VERSION=31`
  不因拆分改变；新增模块必须同步 `cases/signature.py`。
- 日志解析不合成不存在的图片；遥测/git 不可用时仍尽可能绘图。
- `cases` 不复制渲染逻辑；所有流程图仍调用 `flowlog.render`。
- 产物使用临时文件 + `os.replace()`；自定义/增量清理保留失败 issue 的旧图、用户文件和单包产物；
  默认目录画完后按本轮对账清理无关文件（保留本轮产物、输入、失败 issue 旧图与对应现场图，
  `flow` 的旧 `manifest.json` 按无关文件删）。
