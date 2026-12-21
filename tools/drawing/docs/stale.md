# 节点"疑似过时"（默认开，`--no-stale-check` 关闭）

`evidence`/`flow` 拉的是**当时**的日志。图照常产出，但那些节点在新版本里可能早已被改名、删除或改了字段——
读图的人如果不核对，就会拿一张过时的图去解释当前代码。所以渲染时顺手比一次：

1. **版本**：只取 **`资源版本：vX.Y.Z`**（MFA 自己报的，与资源包对得上）。
   **不看安装目录名**：正常安装目录本来就不带版本；带了也只是装机时的名字，更新资源后就是错的——
   实测同一份日志目录名 `beta.42`、资源版本 `beta.58`（2026-11-02 用户反馈），拿目录名当基线会把
   基线整体前移、多标一堆"疑似过时"。判出来的版本会作为一条绿色注记写在图顶部。
   来源四处，按顺序找：

   - **日志自己**（取最后一条——同一份日志里可能先后两个版本，如 `log-20261102.log` 的
     `08:38:15 beta.58` 与 `08:38:54 beta.61`）；
   - 日志里没有（原生 `debug/maafw.log` 就是这种，那行是 MFAAvalonia 写的）→ 去**同装
     `logs/log-*.log`** 借，按"这段内容的末尾时刻"挑那一刻生效的那条，注记标明
     「取自 MFA 日志 logs/log-*.log」；
   - 都没有 → **遥测证据包**会从 `evidence.json` 的 `event.release`（Sentry 事件字段，
     形如 `MFA@v2.16.1+MaaAshArms@v1.0.0-beta.61`）取资源版本，注记标明
     「取自遥测证据包 evidence.json 的 release」。这条是
     `python tools/drawing/cli.py flow --case temp/evidence/<问题号>/debug` 的主路径——
     原生 maafw.log 没有「资源版本」那行，同装 MFA 界面日志也不会被 `evidence` 下载，
     所以只能靠遥测自己报的 release 兜底。

   - **安装根 `interface.json`**：MXU 没有 MFA 面板日志，原生 `maafw.log` 也不写「资源版本」；
     如果日志位于 `<安装根>/debug/`，读同层 `interface.json` 的 `version` 字段，注记标明
     「取自安装根 interface.json 的当前版本」。文件的 mtime 晚于这段日志末尾时不用——
     那说明安装是在日志之后更新的，当前版本不能代表那次运行。macOS 的 MXU 日志在
     `~/Library/Application Support/MXU/debug`，与安装根不在一起，取不到就按下一档处理。

   四处都没有就不做这项检查，注记写明原因（遥测附件只带日志尾部、且 `evidence.json` 没记到
   release 时，实测 `PYTHON-25`/`28`/`2F`/`2G` 里取不到）。

2. **节点所在模块**：读当前 `assets/resource/pipeline/*.json` 的顶层 key。找不到 → 再分两种：
   - 日志里有运行期覆写记录（`handle_context_override_pipeline` 的 `pipeline_override` /
     `Context::override_pipeline`）建出过这个名字 → 记成**「由运行期覆写合成」**，单独一条注记。
     `agent/shared/generic.py:BaseErrorNextReco` 在同一个 next 连续 10 轮没命中时会覆写出
     `<父节点>ErrorNext`（`recognition: DirectHit` + `custom_action: BaseTaskStopErrorAct`），
     它只存在于运行期，pipeline JSON 里永远没有（实测 `PYTHON-3C` 的
     `EscortEnterAcceptErrorNext` 既是失败节点、也被报成"已找不到"）；
   - 其余记进"已被改名或删除"那条注记（这是事实，不是推测；例如 `TrainClickArrow` /
     `TrainEnsureHome` / `TrainEnsureInfo`）。

3. **比定义**：`git show <tag>:<pipeline 文件>` 取那个版本的定义，与当前定义逐字段比（按键排序，
   避免键顺序造成假差异）。**不同 → 节点名后标「疑似过时」**；图上注记写 `模块@短hash`，
   终端那条把"最近一次改动该模块的提交"写全。定义一字未动的节点不标。

**只标疑似，不判断是否真的过时**：边界先后、字段增删、注释都算"不同"，到底有没有影响这个节点的行为
要人核对。

命中时**画完图后会额外打一段**（`lib/flow_from_log.py` 与 `lib/flow_cases.py` 都打，走 stdout，
与产物路径挨着）：

```text
疑似过时：2 个节点在资源版本 v1.0.0-beta.58 之后改过——图里这些节点名带「疑似过时」，改动有没有影响它们的行为要自己核对
  BaseReturnHome（base.json，最新 8c97bf6 2026-10-28T12:08:20+08:00 refactor: 重构 base 模块，使其符合 v3.0 规范）
  TaskTrain（train.json，最新 b39d5cd 2026-10-31T15:12:02+08:00 chore: 更新重构后的过时注释）
```

`cases` 中命中「已修复待发版」的 issue 不再显示「疑似过时」文件名后缀、顶部注记或节点标记；资源版本、历史日志与失败现场仍保留。修复状态变化参与增量选项摘要，正常重跑会更新旧图。

`cases` 还会把这个后缀写进文件名（`_疑似过时`）。图上第二行的注记只给"几个、哪几个、`模块@短hash`"，
完整提交信息在终端那一段里。

几个刻意的选择：

- **按节点定义比，不按"文件有没有提交"**：前者把整个文件和它所有节点一起标上（实测 `beta.42` 之后
  `train.json` 有 6 次提交，42 个节点里 38 个被标，等于没标）；也**不按"名字有没有出现在 diff 里"**——
  `dec9686` 重写 `feidu_gift.json` 时 47 个名字全在增删行里，但其中 4 个节点定义一字未改。
- **版本之后才新增的节点不标**：那时它还不存在，谈不上"过时"。
- **运行期覆写建出来的节点不算"已删除"**：`BaseErrorNextReco` 覆写出的 `<父节点>ErrorNext`
  只活在运行期，pipeline JSON 里没有它属正常。日志里的覆写记录（`pipeline_override`）是唯一
  能区分"合成"与"真的改名/删除了"的证据，所以 `ParsedLog.override_nodes` 记下这批名字，
  `check_stale_nodes(..., override_nodes=…)` 把它们放进 `StaleCheck.synthesized`（单独一条注记），
  不进 `missing`、也不标「疑似过时」。日志里没有覆写记录时（裁断/没打到）退化成旧行为，
  仍报"已找不到"——那是数据不足，不猜。
- **tag 必须在本地**：`git fetch --tags` 之后再跑；缺 tag 时注记会直说，不当成"没有过时节点"。
- **开销**：一次 `git show` 每模块 + 带缓存的 `git log -1` 每模块，一份 42 节点 4 轮的日志多约 4 s
  （1.5 s → 5.7 s，其中大部分是画图本身）。嫌慢就 `--no-stale-check`。
- **基线也可以手动给**：`--version vX.Y.Z`，用于日志/遥测都取不到版本时。

实现：`lib/flowlog/stale.py`；`_definition_changed()` 是"按键排序后逐字段比"的定义。
