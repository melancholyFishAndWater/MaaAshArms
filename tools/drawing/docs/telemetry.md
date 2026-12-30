# 关联遥测问题（`--telemetry`，画图默认开、列表类模式默认关）

画本地包时顺手在**本地遥测库**里反查这个包对应哪个线上问题（库怎么建、怎么清理见
[`tools/sentry` 的「`telemetry`：本地遥测库与反查」](../../sentry/docs/evidence.md#telemetry本地遥测库与反查)）。
查到后：

- 图上标题行写界面任务名与问题号（`<界面任务> · PYTHON-2X`），标题下加一行
  `关联 Issue：<Sentry issue 标题>`，
  注记最前面保留统计行 `遥测问题 PYTHON-2X：12 次 · 最后 11-03 08:52 · v1.0.0-beta.61`；
  唯一候选且已采用时不再重复「匹配到 1 个遥测问题…」一行，多候选时才列候选。
- 产物文件名前缀用问题号（`PYTHON-2X_TaskEscort_task200001359_px33560.png`），比目录名可靠；
- 拿它的 `release` 当「疑似过时」基线（省掉"日志里没有资源版本"那次跳过）。

**列表类模式默认不关联遥测**：`flow --list` / `--list-tasks` / `--list-reco` 只读日志、只打印，
结果不依赖遥测库，所以默认不加载遥测（连本地库也不读，省掉子进程与索引解析）。要在列表输出里
带上遥测注记（`--list` 的提示、`--telemetry-issue` 指定的问题），显式加 `--telemetry`；
`--telemetry-offline` / `--telemetry-issue` 是显式遥测意图（offline 保证只读本地库），单独给也会启用关联。
`--telemetry-refresh` 会联网刷新库，列表模式下必须同时给 `--telemetry`，否则按参数错误退出
（不会被静默忽略或越权联网）；其余修饰参数（`--telemetry-days` / `--telemetry-gap` /
`--telemetry-max-age` / `--telemetry-timeout`）单独给不会启用遥测。画图与 `--telemetry-only`
的默认行为不变。

| 开关 | 作用 |
| --- | --- |
| 默认 | 联网刷新本地库（只补新增/`lastSeen` 变了的 issue），再在本地查 |
| `--telemetry-max-age 300` | 库在这么多秒内刷新过就直接复用、**不起 sentry 子进程**（默认 300；0 = 每次刷新）。本机实测一次刷新 3~5 s（`sentry issue list` + 逐 issue `issue view`），调图时一分钟跑一条命令全是白等 |
| `--telemetry-timeout N` | 单次 Sentry 调用超时秒数（默认 30，最多尝试 3 次） |
| `--telemetry-refresh` | 忽略缓存年龄，强制重新获取所有当前 issue 详情并校验后发布完整快照 |
| `--telemetry-offline` | 只读本地库，不联网 |
| `--no-telemetry` | 完全不做这层关联 |
| `--telemetry-issue PYTHON-2X` | 指定问题号，不自动反查 |
| `--telemetry-only` | 只打印候选问题，不画图 |
| `--telemetry-days N` / `--telemetry-gap N` | 反查的保留天数 / 时间窗天数 |

完整刷新成功时刻记在 `temp/telemetry/issues/index.json` 的顶层 `refreshed_at`（UTC ISO）；`snapshot` 指向 `_snapshots/` 中的完整一代卡片。只有全部请求、校验和暂存写入成功后才原子切换索引；失败保留上一代，不更新成功时间。旧平铺卡片库可读取，下一次成功刷新转换为快照。旧代暂不自动删除，避免其他读者仍在使用它。

在线请求每项最多尝试 3 次，默认单次超时 30 秒（`--telemetry-timeout` 可覆盖）、重试间隔 0.2 秒。列表格式异常、详情缺失、列表达到上限可能截断均不能被标记为完整成功。坏卡片不能命中 300 秒缓存；普通增量刷新会修复，`--telemetry-refresh` 则全量重取当前详情。

**反查给候选、不给唯一答案**：一次运行常有多个失败事件，同一个包可能对应好几个 issue。
只有"恰好一个 `task_id` + `node_id` 全等"时才自动采用，否则取时间最近的并打提示。中/低置信的匹配
**只进终端提示**，不参与三件事：产物命名、`release` 当「疑似过时」基线、图上「关联 Issue /
遥测问题」注记——它们只说明"节点名撞上了"，可能是别的任务、甚至别的用户在同名节点上的失败（实测
`PYTHON-2Y`：3 天前 beta.68 的低置信匹配被当成基线，把当次 beta.73 的 3 个节点标成「疑似过时」，
还挂上不相干的「遥测失败 GiftEnterHome」）。判据在 `telemetry_index.usable_match()`。
**在线刷新最终失败就报错并返回非零，停止绘图与本轮产物清理，不静默使用旧库。** 认证失败也不能以概览卡冒充刷新成功。确实需要使用已有快照时，必须显式指定 `--telemetry-offline`；完全不需要遥测关联则指定 `--no-telemetry`。

## 按版本筛（`--telemetry-version`）

`--telemetry-days` 管的是「本地库留多久」，管不了「画哪些版本」。要只看某一段版本，用 `cases` 的
`--telemetry-version`（`python -m tools.sentry.cli flow` 是同一个实现，参数照传）：

```bash
# 只要 beta.55 及之后
python tools/drawing/cli.py cases --telemetry-bulk --telemetry-version ">=v1.0.0-beta.55"

# 只要 beta.55 ~ beta.60 这一段：两条条件按「且」叠加
python tools/drawing/cli.py cases --telemetry-bulk \
    --telemetry-version ">=v1.0.0-beta.55" --telemetry-version "<=v1.0.0-beta.60"

# 只要一条版本
python -m tools.sentry.cli flow --telemetry-bulk --telemetry-version "==v1.0.0-beta.52"
```

- **写法**：`[运算符]版本`。运算符 `==`（缺省）/ `>=` / `<=` / `>` / `<` / `!=`；版本写
  `v1.0.0-beta.61`、`1.0.0-beta.61`、`v1.0.0`，也接受整串 release
  （`MFA@v2.16.1+MaaAshArms@v1.0.0-beta.61`，取其中的**资源版本**，不是 `MFA@` 那个客户端版本）。
  CI 构建的 `-ci.N-gHASH` 后缀忽略，按 `beta.N` 比较（如 `v1.0.0-beta.105-ci.17-g2692b65`）。
  MXU 2.12.3 的点号预发布 `v1.0.0.beta.112` 与 `-beta.112` 等价：解析按 beta 处理，标签与 `_pack_version`
  统一成 `v1.0.0-beta.112`；不会误判成正式版 `v1.0.0`，也不会因为解析不出被排除在版本范围外。
- **排序口径**：`alpha < beta < rc < 正式版`，同档位比序号，与 `task-trend` / `speed` 的版本排序同一套
  （`tools/sentry/lib/report_common.py` 的 `release_version_key()`）。所以 `>=v1.0.0-beta.61` 也会命中
  `v1.0.0-rc.1` 与 `v1.0.0`；要排除它们再加一条上界。
- **作用范围**：批量出图遍历的 issue 集合、`--telemetry-only` 列出的候选，以及 `--case` 的反查结论。
  `--case` 明确给了的包，若反查到的问题版本不在范围内就整包跳过（终端写明命中的是哪个版本）；
  **只认已经确定身份的命中**（高置信、或显式 `--telemetry-issue`），中/低置信的节点名匹配只进注记，
  不会凭它丢包。对不上任何 issue 的包照画（版本无从判断），只是文件名不带问题号。
- **范围外的旧图会被删掉**：批量出图按筛完的 issue 集合清理输出目录，上一轮画过、这一轮不在范围里的图
  （含 `.mmd`）会被删掉并在终端逐条列出。使用默认 `temp/flow` 时也按本轮对账：范围内摘要一致就
  跳过、不重画，范围外（含未用到的 `.log`、未知文件/目录）删掉；自定义 `--outdir` 只按
  `prune_artifacts` / `prune_scene` 的归属清理、不做整目录对账；`--no-prune` 两者都跳过。
  要留着上一批就换 `--outdir`。
  `--no-prune` 与版本、issue、task、进程和时间窗过滤互斥，不能组合。
- **证据包也要过版本**：issue 跨多个版本，`temp/evidence/<问题号>/` 里的包可能是它早先那次运行的。
  批量出图前用包内版本（清单 `event.release` → 日志「资源版本：」行）核一遍：不在范围内就按最新
  事件重拉（`evidence` 增量判据是 `event.id`，事件变了会重下日志），重拉不了或仍不符就不用这个包，
  退概览卡并在终端说明——不会拿旧版本的日志画一张"看起来是筛选结果"的图。
  本地 `debug/maafw.log` 为 0 字节时按"没有可用日志"处理：批量侧会重新拉取证据包，而不是拿空文件
  直接进入渲染再退概览卡。`evidence` 在 `sentry trace logs` 返回 0 行时会按 `sentry.event_id` 查
  Sentry Logs 拼回日志（MXU 记录挂在另一条 trace 上，详见 [sentry evidence.md](../../sentry/docs/evidence.md)）。
- **被排掉的会分开报数**：`库内 4 个 issue → 命中 1 个（0 个没有可解析 release、3 个版本不在范围内）`。
  `release` 里解析不出本项目版本的 issue **不算命中**——版本未知不能算落进范围。
- **命中的是哪几个会打出来**：紧跟一行 `命中的 issue：PYTHON-…`。本地库会随刷新变（有人 resolve、
  来了新问题），同一命令两次跑的张数本来就会变；要判断变了什么，看这一行加上面刷新时"清掉/新增"
  的提示。要**重跑同一批**（不刷新库）就加 `--telemetry-offline`。
- 条件写错（如 `>=1.0`、`=v1.0.0`）直接报错退出，不会静默当成"没有合条件的 issue"。
- 单日志的 `flow` 子命令没有这个参数：一份日志就是一个版本，没有可筛的集合。
