# 个性化配置

## 目录

- [问题模板](#问题模板)
- [VSCode 插件](#vscode-plugins)
- [代码格式化工具](#代码格式化工具)

## 问题模板

好的模板可以节省您与用户的沟通时间，帮助您更快地找到问题所在。

借鉴于 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights) 项目模板，我们结合 `MaaFramework` 实际使用情况，提供一套可行的选择。

您可以简单的将 `.github/ISSUE_TEMPLATE` 目录下 `cn-bug-report.yaml` 和 `en-bug-report.yaml` 文件中 `MXX` 修改为您自己的项目名称，即可使用。

## VSCode 插件 <a id="vscode-plugins"></a>

好的插件可以提高您的开发效率，事半功倍。

- [Maa Pipeline Support](https://marketplace.visualstudio.com/items?itemName=nekosu.maa-support) | MaaFramework 插件，提供调试、截图、获取ROI、取色等功能
- [markdownlint](https://marketplace.visualstudio.com/items?itemName=DavidAnson.vscode-markdownlint) | Markdown 语法检查插件

## 代码格式化工具

代码格式化可统一代码风格，提高代码可读性，降低代码维护成本。

目前启用的格式化工具如下：

| 文件类型 | 格式化工具 |
| --- | --- |
| JSON/Yaml | [prettier](https://prettier.io/) |
| Markdown | [MarkdownLint](https://github.com/DavidAnson/markdownlint-cli2) |

另外还有 `oxipng` 无损压缩 PNG 图片。

### 利用 Pre-commit Hooks 自动进行代码格式化

1. 确保你的电脑上有 Python、Node 与 `oxipng` 环境（[参数说明](https://github.com/shssoichiro/oxipng)）。

2. 在项目根目录下执行以下命令。

    ```bash
    pip install pre-commit
    pre-commit install
    pwsh -NoProfile -File tools/install-hooks.ps1 -InstallPreCommit
    ```

如果 pip 安装后依然无法运行 pre-commit，请确认 pip 安装地址已被添加到 PATH。

接下来，每次提交时 `pre-commit` 会自动运行格式化工具；`tools/install-hooks.ps1` 还会安装本地 `.git/hooks/post-commit`，让含 PNG 的提交自动追加一条无损压缩提交（见下节）。不要执行 `pre-commit install --hook-type post-commit`，那会覆盖本仓库的 `post-commit` hook。

### 提交含 PNG 时自动追加压缩提交

`.git/hooks/post-commit` 不入库，由 `pwsh -NoProfile -File tools/install-hooks.ps1` 生成（重复执行幂等；已有同名 hook 且非本脚本生成时会报错退出，不覆盖）。提交完成后它检查 `HEAD` 中的 PNG，逐张调用 `node tools/optimize-images.mjs`，只有相对 `HEAD` 字节真正变小的 PNG 才会以 `git commit --no-verify --only -m 'chore: optimize images (lossless)' -- <文件>` 追加一条本地提交。

跳过条件：提交信息以 `chore: optimize images (lossless)` 开头（防递归）、merge commit、rebase / cherry-pick 进行中、当前仍有暂存改动的 PNG、以及 `node` 或 `oxipng` 不可用。非 PNG 图片不处理。追加的提交留在本地，之后 push 会一并带上去。

### 格式化配置

#### Oxipng

`.pre-commit-config.yaml` 中直接调用仓库脚本，避免参数漂移：

```yaml
- repo: local
  hooks:
    - id: optimize-images
      name: optimize PNG images (lossless)
      entry: node tools/optimize-images.mjs
      language: system
      files: \.png$
      types: [file]
```

`tools/optimize-images.mjs`（`npm run optimize:images`）按两遍执行 oxipng（`-o max --fast -Z -s` 与 `-o 2 -s`），两遍都带 `--nc --np --ng`：禁止改变 colorType / 调色板 / 灰度，只重编码压缩流；缺这三个开关时 oxipng 会做有损的颜色空间精简。跑完可用 `node tools/check-png-lossless.mjs` 验无损。

[参数说明](https://github.com/shssoichiro/oxipng)

#### MarkdownLint

对应文件 `.pre-commit-config.yaml` 中以下部分：

```yaml
- repo: https://github.com/DavidAnson/markdownlint-cli2
  rev: v0.13.0
  hooks:
    - id: markdownlint-cli2
      files: ^docs/.*|^README\.md$
      types:
        - markdown
      args: ["--fix", "--config", ".markdownlint.yaml", "#**/node_modules"]
```

配置文件 `.markdownlint.yaml`（仓库根目录，markdownlint-cli2 与 VSCode 插件默认会发现它），[具体规则](https://github.com/DavidAnson/markdownlint/blob/main/doc/Rules.md)。

#### Prettier

对应文件 `.pre-commit-config.yaml` 中以下部分：

```yaml
- repo: https://github.com/pre-commit/mirrors-prettier
  rev: v4.0.0-alpha.8
  hooks:
    - id: prettier
      types_or:
        - yaml
        - json
```

配置文件 `.prettierrc.yaml`，[具体规则](https://prettier.io/docs/en/options.html)。

这里用到了 "prettier-plugin-multiline-arrays" 插件，目的是保持多行数组，不需要则可删去。
关联文件 `package.json` 以及 `package-lock.json`。
