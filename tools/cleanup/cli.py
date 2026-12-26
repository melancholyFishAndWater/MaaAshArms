"""清理工具：pytest 缓存目录与 `temp/` 里过期的东西。

    python tools/cleanup/cli.py pytest [--root DIR] [--dry-run]
    python tools/cleanup/cli.py temp [--root DIR] [--allow-any-root] [--days N] [--ignore NAME]... [--dry-run]
    python tools/cleanup/cli.py all [--dry-run]

`pytest` 删仓库里的 `.pytest_cache` / `pytest-cache-files-*`（为什么会有见 `lib/pytest_cache.py`）。
`temp` 删 `temp/` 下超过 N 天（默认 7）的文件，再清掉空目录；`--root` 只允许指向 `temp/` 或其
子目录（其他目录必须显式加 `--allow-any-root`）。忽略目录的默认值与来源见
`lib/config.py`，可用 `tools/cleanup/config.json` 或 `--ignore` 覆盖。
`all` = 两者依次跑，`.vscode/tasks.json` 调的是它。

退出码：0 = 没有可删的或全部删掉；1 = 有东西删不掉（输出里有原因与提权修法）；2 = 参数/根目录不对。
"""

from __future__ import annotations

import argparse
import errno
import io
import os
import sys
from pathlib import Path

try:  # 作为包导入（tools.cleanup.cli）
    from .lib import config, fs, pytest_cache, temp_clean
except ImportError:  # 直接跑脚本：python tools/cleanup/cli.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from lib import config, fs, pytest_cache, temp_clean  # type: ignore[no-redef]

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEMP = REPO_ROOT / "temp"


def _is_permission_error(exc: OSError) -> bool:
    """拒绝访问类错误：ACL 不归当前用户，普通清理改不动，要靠提权收回。

    Windows 上按 `winerror` 判：5 = 拒绝访问；32（文件被占用）也是 OSError，
    但那是"关掉占用的程序再来一次"就能解决的事，不该给提权建议。
    """
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror == 5
    return exc.errno in (errno.EACCES, errno.EPERM)


def _print_failures(failed: list[tuple[Path, OSError]], total_ok: int) -> None:
    print(f"\n{len(failed)} 个删不掉（{total_ok} 个已处理）：")
    for rel, exc in failed:
        print(f"  {rel}：{exc}")
    if any(_is_permission_error(exc) for _, exc in failed):
        print(
            "\n上面报「拒绝访问」的那些，ACL 不归当前用户（多见于沙箱或别的账户跑过），"
            "普通清理改不动。在管理员 PowerShell 里对每个目录执行一次即可收回：\n"
            '  takeown /f "<目录>" /r /d y ; icacls "<目录>" /reset /t /c'
        )


def _root_or_error(raw_root: Path, label: str) -> Path | None:
    """解析扫描起点，但先拒绝链接/目录联接：resolve() 会跟进去，删除范围会越界。

    只检查起点本身不够：祖先目录是 junction 时起点自己不是链接，但 resolve()
    仍然会把它带到仓库外。所以逐段检查绝对路径的所有祖先。
    """
    absolute = Path(os.path.abspath(raw_root))
    for candidate in (absolute, *absolute.parents):
        if fs.is_link(candidate):
            print(f"{label}的路径包含符号链接/目录联接，拒绝跟随：{candidate}")
            return None
    return absolute.resolve()


def _read_ignore_files(
    raw_paths: list[str] | None, default_file: Path
) -> list[str] | None:
    """读显式 `--ignore-file` 与默认 `<root>/.cleanupignore`；显式文件缺失返回 None。

    默认文件不存在不算错（同一次清理可以只用 config.json 的 ignore）。显式给的文件
    找不到时由调用方报参数错误，避免用户以为规则已经生效。
    """
    patterns: list[str] = []
    for raw in raw_paths or []:
        path = Path(raw).expanduser()
        if not path.is_file():
            print(f"--ignore-file 不存在：{path}")
            return None
        try:
            patterns.extend(config.load_ignore_file(path))
        except OSError as exc:
            print(f"--ignore-file 读取失败：{path}：{exc}")
            return None
    try:
        default_file.stat()
    except FileNotFoundError:
        pass
    except OSError as exc:
        print(f"忽略规则无法访问，已中止清理：{default_file}：{exc}")
        return None
    else:
        if default_file.is_file():
            try:
                patterns.extend(config.load_ignore_file(default_file))
            except OSError as exc:
                print(f"忽略规则读取失败，已中止清理：{default_file}：{exc}")
                return None
    return patterns


def cmd_pytest(args: argparse.Namespace) -> int:
    if args.root is not None and not args.root.strip():
        print("--root 不能为空")
        return 2
    raw_root = Path(args.root).expanduser() if args.root else REPO_ROOT
    root = _root_or_error(raw_root, "扫描起点")
    if root is None:
        return 2
    if not root.is_dir():
        print(f"扫描起点不是目录：{root}")
        return 2
    removed, failed = pytest_cache.clean(root, args.dry_run)
    if not removed and not failed:
        print(f"没有 pytest 缓存目录：{root}")
        return 0
    for rel in removed:
        print(f"{'将删除' if args.dry_run else '已删除'} {rel}")
    if args.dry_run:
        if failed:
            _print_failures(failed, len(removed))
            return 1
        print(f"共 {len(removed)} 个；去掉 --dry-run 再跑一次才真的删")
        return 0
    if failed:
        _print_failures(failed, len(removed))
        return 1
    print(f"共删除 {len(removed)} 个 pytest 缓存目录")
    return 0


def cmd_temp(args: argparse.Namespace) -> int:
    if args.root is not None and not args.root.strip():
        print("--root 不能为空")
        return 2
    raw_root = Path(args.root).expanduser() if args.root else DEFAULT_TEMP
    root = _root_or_error(raw_root, "要清理的目录")
    if root is None:
        return 2
    if not args.allow_any_root and not root.is_relative_to(DEFAULT_TEMP):
        print(
            f"--root 只允许清理 temp/ 或其子目录（{DEFAULT_TEMP}），拒绝：{root}；"
            "确实要清理其他目录请显式加 --allow-any-root"
        )
        return 2
    if not root.is_dir():
        print(f"要清理的目录不存在：{root}")
        return 2
    default_days, default_ignore = config.load_config()
    days = args.days if args.days is not None else default_days
    file_patterns = _read_ignore_files(
        getattr(args, "ignore_file", None),
        root / config.DEFAULT_IGNORE_FILE,
    )
    if file_patterns is None:
        return 2
    ignore = {name for name in default_ignore if name.strip()} | {
        name for name in args.ignore if name.strip()
    } | set(file_patterns)
    report = temp_clean.clean(root, days, ignore, args.dry_run)
    action = "将删除" if args.dry_run else "已删除"
    for rel in report.removed_files:
        print(f"{action} 文件 {rel}")
    for rel in report.removed_dirs:
        print(f"{action} 空目录 {rel}")
    print(
        f"{action} {len(report.removed_files)} 个文件（{report.freed_text}）、"
        f"{len(report.removed_dirs)} 个空目录；保留 {days} 天；"
        f"忽略：{'、'.join(sorted(ignore))}"
    )
    if args.dry_run:
        print("去掉 --dry-run 再跑一次才真的删")
    if report.failed:
        _print_failures(report.failed, len(report.removed_files))
        return 1
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    days, ignores = config.load_config()
    code = 0
    action = "将删除" if args.dry_run else "已删除"
    temp_root = _root_or_error(DEFAULT_TEMP, "temp 目录")
    if temp_root is not None and temp_root.is_dir():
        file_patterns = _read_ignore_files(
            getattr(args, "ignore_file", None),
            temp_root / config.DEFAULT_IGNORE_FILE,
        )
        if file_patterns is None:
            return 2
        report = temp_clean.clean(
            temp_root, days, set(ignores) | set(file_patterns), args.dry_run
        )
        print(
            f"temp：{action} {len(report.removed_files)} 个文件（{report.freed_text}）、"
            f"{len(report.removed_dirs)} 个空目录"
        )
        if report.failed:
            _print_failures(report.failed, len(report.removed_files))
            code = 1
    elif temp_root is not None:
        print(f"temp 目录不存在，跳过：{temp_root}")
    else:
        code = 2
    removed, failed = pytest_cache.clean(REPO_ROOT, args.dry_run)
    print(f"pytest：{action} {len(removed)} 个缓存目录")
    if failed:
        _print_failures(failed, len(removed))
        code = 1
    if args.dry_run:
        print("去掉 --dry-run 再跑一次才真的删")
    return code


def create_argument_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="清理 pytest 缓存目录，以及 temp/ 下超过保留期的文件与空目录。",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    pytest_parser = sub.add_parser("pytest", help="删 .pytest_cache / pytest-cache-files-*")
    pytest_parser.add_argument("--root", default=None, help=f"扫描起点（默认 {REPO_ROOT}）")
    pytest_parser.add_argument("--dry-run", action="store_true", help="只列出，不删")
    pytest_parser.set_defaults(func=cmd_pytest)

    temp_parser = sub.add_parser("temp", help="删 temp/ 下超过保留期的文件与空目录")
    temp_parser.add_argument(
        "--root", default=None, help=f"要清理的目录（默认 {DEFAULT_TEMP}；只允许 temp/ 下）"
    )
    temp_parser.add_argument(
        "--allow-any-root",
        action="store_true",
        help="允许 --root 指向 temp/ 之外的目录（默认拒绝，避免误删源码/资源）",
    )
    temp_parser.add_argument(
        "--days",
        type=int,
        default=None,
        help=f"保留天数（默认取 config.json，缺省 {config.DEFAULT_DAYS}）",
    )
    temp_parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="NAME",
        help="额外忽略的名称或相对路径模式（可重复；默认忽略项见 config.json）",
    )
    temp_parser.add_argument(
        "--ignore-file",
        action="append",
        default=[],
        metavar="PATH",
        help="额外读取一个忽略文件（可重复；一行一个模式）。默认自动读取 "
        f"<root>/{config.DEFAULT_IGNORE_FILE}",
    )
    temp_parser.add_argument("--dry-run", action="store_true", help="只列出，不删")
    temp_parser.set_defaults(func=cmd_temp)

    all_parser = sub.add_parser("all", help="先清 temp 过期文件，再删 pytest 缓存")
    all_parser.add_argument("--dry-run", action="store_true", help="只列出，不删")
    all_parser.add_argument(
        "--ignore-file",
        action="append",
        default=[],
        metavar="PATH",
        help="额外读取一个忽略文件（可重复）。默认自动读取 "
        f"{DEFAULT_TEMP / config.DEFAULT_IGNORE_FILE}",
    )
    all_parser.set_defaults(func=cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    parser = create_argument_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    if getattr(args, "days", None) is not None and args.days < 1:
        print("--days 必须 >= 1")
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
