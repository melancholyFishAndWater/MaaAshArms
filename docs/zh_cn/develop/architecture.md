# 项目架构

> 本文描述**入库的项目结构**与各层之间的调用关系，不含本机运行产物、构建产物、
> 缓存与临时目录（见末尾「不计入架构的本机目录」）。2026-12-27 更新。
> MXU 构建与发布信息按 2026-12-27 核对。
>
> 面向开发者；用户侧的使用说明在 [README.md](../../../README.md)，开发上手步骤在
> [如何开发](how_to_develop.md)。

## 1. 运行时链路

```text
MXU v2.12.3（GUI，由 CI 下载进发布包；AGPL-3.0）
    │ 读 assets/interface.json（ProjectInterface V2）
    │ 按 task[].entry 投递任务
    ▼
MaaFramework v5.15.0（Tasker，执行 pipeline 节点）
    │ 节点里 recognition/action 为 Custom 时，经 AgentServer 反向请求
    │ socket_id 由 MXU 通过 argv 传入
    ▼
agent/main.py（Python 子进程，AgentServer.start_up(socket_id)）
    │ 各任务模块用装饰器注册自定义识别/动作
    ▼
assets/resource/pipeline/*.json + image/ + model/
```

- GUI 与框架的版本由 `.github/workflows/install.yml` 顶部的 `MAAFW_VERSION` /
  `MXU_VERSION` 固定，当前为 `v5.15.0` / `v2.12.3`。
- 开发态 `assets/interface.json` 使用 `uv run --directory {PROJECT_DIR}/.. --locked python -u ./agent/main.py`；
  发布态完整覆盖为包内 Python（资源包使用宿主 Python），参数为 `-u ./agent/main.py`。
  `controller` 为 `Adb`、`display_short_side: 720`。
- agent 侧把日志目录固定到 `<安装根>/debug/agent`（`agent/main.py` 的 `main()`），
  并做 `pi_log_snapshot()` / `pi_check_maafw_version()` 版本核对。
- 失败遥测由 MXU 上报 Sentry；`assets/interface.json` 的 `telemetry.sentry` 只有
  `dsn` 与 `failure_attachments_sample_rate` 两个键。

## 2. 入库的顶层目录

`git ls-tree -d HEAD` 得到 9 个目录：

| 目录 | 职责 |
| --- | --- |
| `assets/` | 资源与项目接口：`interface.json` + `resource/`（pipeline / 任务选项 / 图片 / 模型） |
| `agent/` | MaaFramework 的 Python agent 子进程，任务逻辑与共用件 |
| `Android/` | Android APK 打包入口与配置（`Android/package.py`、`profile.yaml`） |
| `tools/` | 发布打包、校验、遥测分析、绘图、性能、清理、编辑器 schema |
| `tests/` | agent 纯逻辑打桩测试（不连设备、不起 GUI） |
| `docs/` | 中文开发文档与白板 |
| `.github/` | CI 工作流、changelog 配置、Issue/PR 模板 |
| `deps/tools/` | MaaFramework 的 schema 快照（入库文件，不会自动同步） |
| `.vscode/` | 编辑器设置、任务、调试配置与 pipeline schema 引用 |

根目录的主要文件：

| 文件 | 作用 |
| --- | --- |
| `README.md` | 面向用户的介绍、功能列表、下载方式 |
| `AGENTS.md` | 本仓库工作约定的索引（被 `.gitignore` 忽略，不入库） |
| `package.json` / `package-lock.json` / `pnpm-lock.yaml` | Node 工具链，钉住 `@nekosu/maa-tools` 1.1.3 |
| `pyproject.toml` / `uv.lock` | Python 依赖声明与锁定版本，运行依赖和 build/dev 组统一维护 |
| `requirements.txt` | 从 `uv.lock` 导出的发布运行依赖清单，不含依赖组 |
| `.python-version` | 开发 Python 版本：3.13 |
| `maatools.config.mts` | `npx @nekosu/maa-tools check` 的配置，必须在仓库根跑 |
| `.gitmodules` | `assets/MaaCommonAssets` 子模块指向 MaaXYZ/MaaCommonAssets |
| `LICENSE` / `logo.png` | 项目资源与 agent 的 MIT 许可（含包内 MXU 的 AGPL 组合说明）与图标 |

## 3. 资源层 `assets/`

`assets/interface.json` 是 PI V2 的入口，`interface_version: 2`、
`version: "1.0.0-beta.110"`。当前声明 14 个任务、10 个 `import` 片段。

| 内容 | 位置 | 数量 / 说明 |
| --- | --- | --- |
| 任务入口 | `interface.json` 的 `task[].entry` | 14 个，如 `TaskStartUp` / `TaskEntrust` / `TaskFactory` |
| 任务选项片段 | `resource/tasks/option/` | 9 个 json，`import` 里逐项引用 |
| 预设片段 | `resource/tasks/preset/default.json` | 1 个 |
| 节点定义 | `resource/pipeline/*.json` | 22 个 json（`base.json` 为通用节点） |
| 识别模板图片 | `resource/image/` | 107 个文件 |
| OCR 模型 | `resource/model/ocr/` | 3 个文件（`det.onnx` / `rec.onnx` / `keys.txt`），不入库，CI 打包时下载 |
| 公告文本 | `resource/announcement/` | 5 个文件，`welcome` 指向 `0-welcome.md` |

## 4. agent 层 `agent/`

- 入口 `agent/main.py`：`Tasker.set_log_dir()` → 版本核对 →
  `AgentServer.start_up(socket_id)` → `join()` → `shut_down()`。
- 顶层 17 个模块：`main.py`、`maafw_paths.py`、`parent_tracker.py`、`runtime_check.py`、`store.py`
  与各任务模块（`battle_*.py` / `entrust.py` / `escort.py` 等）。
- 共用件在 `agent/shared/`：`agentlog.py`、`generic.py`、`params.py`、
  `pienv.py`、`rect.py`、`direct.py`。
- 三条固定约定：新模块必须在 `agent/main.py` 导入（装饰器只在导入时注册）；
  两个目录都注入 `sys.path`，模块一律按顶层名互导；`agent/shared/` 不放
  `__init__.py`，避免同名模块被加载两份。

## 5. 工具层 `tools/`

根目录脚本属于构建与发布链路；各子目录是独立工具，入口都是 `cli.py`
（`ci/` 与 `vscode/` 除外）。

| 位置 | 入口 | 职责 |
| --- | --- | --- |
| `tools/` 根 | `install.py` / `configure.py` | 按 tag 打包发布包、配置 OCR 资源 |
| `tools/` 根 | `sync-schema.mjs` / `optimize-images.mjs` / `check-png-lossless.mjs` | schema 快照同步、图片优化与无损检查 |
| `tools/ci/` | `setup_python_runtime.py` / `smoke_packaged_agent.py` | 给发布包准备随身解释器、包内冒烟 |
| `tools/validation/` | `cli.py` | `check-python` / `validate-refs` / `validate-schema` / `check-sentry-offline`；另有 `check_pyright.mjs` |
| `tools/sentry/` | `cli.py` | 遥测分析与出图（`fetch` / `task-failure` / `flow` / `selftest` 等），另有 `issue-resolve`（本地 `pre-push` 按提交正文关闭 issue） |
| `tools/drawing/` | `cli.py` | 由日志与证据包生成流程图、白板图 |
| `tools/perf/` | `cli.py` | 合成性能基准与真实日志轮次统计 |
| `tools/cleanup/` | `cli.py` | 清理 pytest / temp 产物 |
| `tools/vscode/` | — | 编辑器补全用的 pipeline 片段骨架与 `default_pipeline.json` 默认值 schema |

改完 `tools/` 下任何脚本要按 `tools/validation/README.md` 的「改完脚本的验收」
跑校验：`check-python`、`validate-refs`（含 `--self-test`）、ruff、
`check_pyright.mjs`，以及被改脚本自己的 `--help` 与自检。

## 6. CI / 发布

`.github/workflows/` 有 7 个工作流：

| 工作流 | 触发 | 主要 job / 作用 |
| --- | --- | --- |
| `check.yml` | push `main`（paths）/ PR（paths）/ 手动 | `resource`：requirements 导出核对、`check-python`、maa-tools check、`validate-schema`、`validate-refs`、Android 版本配对测试、`pytest` |
| `install.yml` | push tag `v*` / PR（paths）/ 手动 | `meta` → `install` / `android` / `changelog` → `release` |
| `android.yml` | PR（paths）/ 手动 | 调 `android-build.yml` 出临时 APK；手动可选 release，但不创建 GitHub Release |
| `android-build.yml` | `workflow_call`（由 `android.yml`、`install.yml` 调用） | 复用 APK 构建流程（debug 两个工件、正式 release 三个） |
| `mirrorchyan_release.yml` | 手动；`install.yml` 的 `release` job 也会 `gh workflow run` 调用 | 上传发布包到 MirrorChyan |
| `mirrorchyan_release_note.yml` | 手动 / `release: edited`；`install.yml` 的 `release` job 也会 `gh workflow run` 调用 | 上传版本说明到 MirrorChyan |
| `sync_schema_files.yml` | push `main`（paths）/ 手动 | 按 `install.yml` 的 `MAAFW_VERSION` 同步六份 schema 到 `deps/tools`，校验后提交默认分支；sha256 未变则跳过 |

两个 MirrorChyan 工作流仅在仓库 owner 为 `melancholyFishAndWater` 时执行。

- `install.yml` 的 `meta` 用 `git describe --tags --match "v*"` 算 tag，
  产出 `is_release` / `is_prerelease`；`release` job 的 `if` 是
  `needs.meta.outputs.is_release == 'true'`。
- `install` job 的桌面构建下载 MXU 的 release，与同一版本 MaaFramework、随身 Python 组装发布包；
  六个平台/架构均只构建 MXU，发布包名为 `MaaAshArms-<平台>-<架构>-<tag>.zip`。正式 tag 另由
  `android` job 构建三个 APK（`universal` / `arm64-v8a` / `x86_64`），由 `release` job 一并发布。
  `changelog` 用 `.github/cliff.toml` 生成 CHANGES.md；
  `release` 先建 draft 再用 `gh release edit --draft=false` 发布。
- 正式版（`is_prerelease == 'false'`）在打包前把 `agent/shared/agentlog.py` 的
  `file_handler.setLevel(TRACE)` 字节替换成 `file_handler.setLevel(logging.INFO)`，
  并在 `Install` 后断言 `install/agent/shared/agentlog.py` 是 INFO；匹配数不是 1 直接失败。
  预发布 tag 与分支/PR 工件跳过该步骤、保持 TRACE，仓库源码不改，所以包内这一行与仓库有差异。
- 同一批步骤还在正式版打包前把 `assets/interface.json` 的
  `telemetry.sentry.failure_attachments_sample_rate` 从 `1` 改成 `0.25`，`Install` 后按 JSON 值断言；
  预发布 tag 与分支/PR 工件保持 `1`。仓库源码里该值固定为 `1`，只在发布包内被改写。
  Android APK 走独立打包入口（`Android/package.py stage`），由 `android-build.yml` 调用，不在桌面 install 流程内。
- MXU 固定 `v2.12.3`，包内保留 `MXU-LICENSE`（AGPL-3.0）和 `MXU-NOTICE`（上游 tag 与对应源码链接），
  项目资源与 agent 的 MIT `LICENSE` 不变，根 `LICENSE` 末尾另有组合分发说明。原生库及插件位于包内
  `maafw/`，`MaaAgentBinary` 位于 `maafw/MaaAgentBinary/`；agent 同样复用这份库，不携带第二套。
- 本地组装 MXU：先准备对应平台的 `deps/`、MXU 解压目录和 Python 运行时，再执行
  `uv run --locked --only-group build python tools/install.py <版本> <平台> <架构> --mxu-dir <目录> --python-runtime <目录>`。
  `--mxu-version` 默认 `v2.12.3`，使用其它版本时显式传入对应上游 tag；CI 从 `MXU_VERSION` 同步传入。
  当前仍按裸目录 ZIP 分发：macOS 从上游 `mxu.app/Contents/MacOS/mxu` 提取入口，不生成 DMG；
  GUI 启动、设备连接及任务执行须在对应平台另行验收，离线布局测试不证明这些行为成功。
- `check.yml` 使用 `uv sync --locked` 的开发环境；`install.yml` 使用 `--only-group build`，
  不向构建解释器安装 agent 依赖。两者固定 uv `0.12.22` 并核对发布清单导出结果。
  `pyproject.toml`、`uv.lock`、`requirements.txt`、`.python-version` 的变更都会触发对应工作流。
- `check.yml` 里 `validate-schema` 显式排除 `assets/resource/announcement` 与
  `assets/resource/tasks`（后者是 PI 片段，另用 `--task-dirs` 单查）。

## 7. 依赖固定点

| 依赖 | 固定方式 |
| --- | --- |
| Python / MaaFramework | `pyproject.toml` 声明、`uv.lock` 锁定；发布清单导出 `maafw==5.15.0`，与 `install.yml` 的 `MAAFW_VERSION` 一致 |
| MXU | `install.yml` 的 `MXU_VERSION: v2.12.3` |
| Node 工具 | `package.json` 的 `@nekosu/maa-tools: 1.1.3` + 两份 lockfile |
| schema 快照 | `deps/tools/*.schema.json` 与 `schema-manifest.json`，由 `tools/sync-schema.mjs` 手动同步 |
| 通用资源 | `.gitmodules` 的 `assets/MaaCommonAssets` 子模块 |

## 8. 文档与约定

- `docs/zh_cn/develop/`：开发上手、节点命名与分类、任务链结构、agent、
  GUI 调试、个性化配置、FAQ、PR 规范，以及本文（项目架构）。
- `.markdownlint.yaml`：`npm run lint:md`（`npx markdownlint-cli2 --config .markdownlint.yaml "docs/**/*.md"`）的规则。
  工作区里的 `docs/白板/` 是未入库的白板目录。
- `.agents/`：AI 助手的项目记忆，按「开工前先查项目记忆」使用，其中
  `.agents/<领域>.md` 放结论、`.agents/evidence/<同名>.md` 放论据。
  `AGENTS.md` 与 `.agents/` 都被 `.gitignore` 忽略，不属于交付内容。
- 规范文档与校验脚本的版本号成对：`node-naming.md` ↔ `NAMING_SPEC_VERSION`、
  `pipeline-structure.md` ↔ `STRUCT_SPEC_VERSION`，改规则要同步常量。

## 9. 不计入架构的本机目录

以下目录在工作区存在但被 `.gitignore` 忽略，或是运行/构建产物，
不属于项目结构（出处：`.gitignore:443-474`）：

- 构建与发布产物：`build/`、`install/`、`deps/*`（但 `deps/.gitkeep` 与
  `deps/tools/` 的 schema 入库）、`assets/agent`（`install.py` 拷出的副本）、
  `assets/config`、`assets/debug`、`assets/resource/config`、`assets/resource/debug`。
- 解释器与缓存：`.python-runtime*/`、`node_modules/`、`.pytest_cache/`、
  `pytest-cache-files-*`、`temp/`、`.ruff_cache/`（自带 `.gitignore`）、
  `.firecrawl/*`。
- 运行日志：`debug/`（`maafw.log`、`mxu-tauri.log`、`on_error/`）；macOS 位于
  `~/Library/Application Support/MXU/debug`，工作区不存在。
- 素材与工具：`ffmpeg/*`。
- 编辑器与个人笔记：`.obsidian/`、`白板/`、`.agents/`、`AGENTS.md`、`scripts/`。
