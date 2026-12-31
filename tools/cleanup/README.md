# tools/cleanup —— 清理工具

清理两类东西：pytest 留下的缓存目录，以及 `temp/` 下超过保留期的文件与空目录。

- 模块分布、编写约束、该工具的功能取舍：[`AGENTS.md`](AGENTS.md)
- 为什么会有 pytest 残留在仓库根、保留策略的边界：[`docs/rules.md`](docs/rules.md)
- 改代码前要跑的校验：[`tools/validation/README.md`](../validation/README.md)

## 用法

```bash
python tools/cleanup/cli.py pytest                 # 删 .pytest_cache / pytest-cache-files-*
python tools/cleanup/cli.py pytest --dry-run       # 只列出会删什么
python tools/cleanup/cli.py pytest --root D:/repo  # 换扫描起点（默认仓库根）

python tools/cleanup/cli.py temp                   # 删 temp/ 下超过 7 天的文件 + 空目录
python tools/cleanup/cli.py temp --dry-run
python tools/cleanup/cli.py temp --days 3          # 换保留天数
python tools/cleanup/cli.py temp --root temp/flow  # 只清 temp/ 下的子目录（默认只允许 temp/ 内）
python tools/cleanup/cli.py temp --root D:/tmp/x --allow-any-root  # 其他目录要显式放行
python tools/cleanup/cli.py temp --ignore logs     # 额外忽略名称/路径模式（可重复）
python tools/cleanup/cli.py temp --ignore-file temp/.cleanupignore
python tools/cleanup/cli.py all --ignore-file temp/.cleanupignore

python tools/cleanup/cli.py all                    # 先清 temp，再删 pytest 缓存（VS Code 自动任务用这个）
```

`all` 的保留天数与额外忽略项只从 `tools/cleanup/config.json` 与默认 `.cleanupignore` 取，不接 `--days` / `--ignore`；`--ignore-file` 可额外指定。需要细调时分开跑 `temp`。

`temp --root` 只允许指向 `temp/` 或其子目录（解析后判断）；指向仓库其它位置会按参数错误退出 2，确需清理其他目录时显式加 `--allow-any-root`。`--root` 路径（含所有祖先）若是符号链接 / 目录联接也会拒绝。

## 配置

`tools/cleanup/config.json`：

```json
{
    "days": 7,
    "ignore": ["flow", "reports", "M9A", "MaaFramework", "telemetry", "sentry-cfg", "uvcache", "uvtools"]
}
```

- `days`：`temp` 的文件保留天数，`--days` 可临时覆盖。
- `ignore`：名称或相对路径模式。不含 `/` 的名称在 `temp/` 下任意层级匹配（旧的目录名语义不变）；含 `/` 的按相对路径 glob 匹配。`--ignore NAME` 在它之上追加。
- 默认忽略的是"删了要重新下载/重登/重新分析"的目录：`flow`（流程图产物）、`reports`（分析报告缓存）、`M9A` / `MaaFramework`（参考仓库副本）、`telemetry`（遥测工件缓存）、`sentry-cfg`（Sentry 凭据副本）、`uvcache` / `uvtools`（`uvx` 包缓存）。

### 忽略文件

在被清理目录根部放 `.cleanupignore`（`temp` 默认是 `temp/.cleanupignore`），或给 `--ignore-file PATH`（可重复）：

```text
# 每行一个模式；空行与 # 开头的行忽略
keep.json
logs/
*.log
sub/secret.bin
flow/**
```

- 不含 `/` 的模式按**名字**匹配任意层级（`keep.json` 会命中 `temp/a/keep.json`）。
- 含 `/` 的模式按相对路径做 glob（`sub/secret.bin`、`**/keep.txt`、`flow/**`）。
- 末尾 `/` 只匹配目录；`flow/**` 会连 `flow` 目录本身一起跳过。
- `.cleanupignore` 文件本身不会被清理；显式 `--ignore-file` 路径不存在时按参数错误返回 2。
- `.cleanupignore` 存在但读不出来（被占用、权限拒绝）时按参数错误返回 2，不继续清理；否则保护规则会静默失效。

## 行为

- `temp` 只删**文件**（mtime 早于保留期），然后自底向上删**空目录**；`temp/` 根目录本身不删。
- 不跟随符号链接 / 目录联接（`temp` 扫描直接跳过；`pytest` 只删链接本身）；被忽略的子树整个跳过。
- 只读位的文件/目录会先清只读位再删；`拒绝访问`（ACL 不归当前用户）删不掉的会列出来并给提权修法。
- `--dry-run` 只打印计划，不改磁盘。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 没有可删的，或全部删掉 |
| 1 | 有东西删不掉（输出里有原因；`拒绝访问` 会附 `takeown` / `icacls` 修法） |
| 2 | 参数不对，或 `--root` 指向的目录不存在 |
