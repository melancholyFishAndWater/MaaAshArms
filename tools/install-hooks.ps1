<#
.SYNOPSIS
    安装本地 post-commit hook：提交含 PNG 时自动追加一条无损压缩提交。
.DESCRIPTION
    只写入受管理的 .git/hooks/post-commit；若该文件已存在且不是本脚本生成，直接报错退出，不覆盖用户手改内容。
    加 -InstallPreCommit 时额外执行 pre-commit install（需已安装 pre-commit；首次拉 hook 环境需联网）。
    不要执行 pre-commit install --hook-type post-commit，那会覆盖本 hook。
#>
param(
    [switch] $InstallPreCommit
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$gitDir = (& git rev-parse --absolute-git-dir).Trim()
if ($LASTEXITCODE -ne 0) {
    throw '无法定位 git 目录，请在仓库内运行。'
}
$hookDir = Join-Path $gitDir 'hooks'
if (-not (Test-Path $hookDir)) {
    New-Item -ItemType Directory -Force -Path $hookDir | Out-Null
}

$hookPath = Join-Path $hookDir 'post-commit'
$marker = 'managed-by: optimize-images-post-commit'
if ((Test-Path $hookPath) -and -not ((Get-Content -Raw $hookPath) -match [regex]::Escape($marker))) {
    throw "$hookPath 已存在且不是本脚本生成；请先备份或删除后再运行。"
}

$repoSh = $repoRoot -replace '\\', '/'
$body = @'
#!/bin/sh
# managed-by: optimize-images-post-commit
# 由 tools/install-hooks.ps1 生成；删掉本文件即停用。
repo='__REPO_ROOT__'
cd "$repo" || exit 0

# 防递归：本 hook 追加的压缩提交不再触发
subject=$(git log -1 --format=%s)
case "$subject" in
    'chore: optimize images (lossless)'*) exit 0 ;;
esac

# 跳过 merge commit 与 rebase / cherry-pick 进行中
git_dir=$(git rev-parse --absolute-git-dir) || exit 0
for marker in rebase-apply rebase-merge CHERRY_PICK_HEAD MERGE_HEAD; do
    if [ -e "$git_dir/$marker" ]; then exit 0; fi
done
parents=$(git rev-list --parents -n 1 HEAD | wc -w)
if [ "$parents" -gt 2 ]; then exit 0; fi

# 只取本次提交引入的 PNG；若该文件当前还有暂存改动则跳过，避免覆盖用户暂存内容
pngs=$(git -c core.quotepath=false diff-tree --root --no-commit-id --name-only -r HEAD | grep -i '\.png$')
if [ -z "$pngs" ]; then exit 0; fi

set --
while IFS= read -r f; do
    [ -n "$f" ] || continue
    [ -f "$f" ] || continue
    if [ -n "$(git diff --cached --name-only -- "$f")" ]; then continue; fi
    set -- "$@" "$f"
done <<EOF
$pngs
EOF
[ "$#" -gt 0 ] || exit 0

if ! node tools/optimize-images.mjs "$@" >/dev/null 2>&1; then
    printf 'optimize-images: node/oxipng 不可用，跳过自动压缩\n' >&2
    exit 0
fi

# 只把相对 HEAD 真正变了字节的 PNG 追加提交，且仅提交这些路径
changed=''
for f in "$@"; do
    if [ "$(git hash-object -- "$f")" != "$(git rev-parse --verify "HEAD:$f")" ]; then
        changed="${changed}${f}"$(printf '\n')
    fi
done
[ -n "$changed" ] || exit 0

set --
while IFS= read -r f; do
    [ -n "$f" ] && set -- "$@" "$f"
done <<EOF
$changed
EOF

git commit --no-verify --only -m 'chore: optimize images (lossless)' -- "$@" >/dev/null 2>&1 || exit 0
exit 0
'@.Replace('__REPO_ROOT__', $repoSh)

[System.IO.File]::WriteAllText($hookPath, $body, (New-Object System.Text.UTF8Encoding($false)))
Write-Output "Installed: $hookPath"

if ($InstallPreCommit) {
    if (Get-Command pre-commit -ErrorAction SilentlyContinue) {
        & pre-commit install
        if ($LASTEXITCODE -ne 0) {
            throw 'pre-commit install 失败。'
        }
    } else {
        Write-Output 'pre-commit 未安装：先 pip install pre-commit，再执行 pre-commit install。'
    }
}
