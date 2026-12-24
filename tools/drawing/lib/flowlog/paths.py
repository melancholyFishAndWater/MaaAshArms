"""仓库根、默认产出目录与绘图产物清理。

包内文件在 `tools/drawing/lib/flowlog/`，所以仓库根是上溯四级；产出默认落到
`<仓库根>/temp/flow`，不写到日志旁边。改目录层级要同步改 `parents[N]`，
`check_python.py` 的 repo-root 检查会拦级数不符。

默认产出目录 `temp/flow` 按本轮对账，旧绘图移入同级 flow-cache。
`flow` / `cases` / `latest` 画完后调用 `reconcile_outdir()`：保留本轮输入、本轮产物
（含按 manifest 复用/跳过的旧图、bulk 失败 issue 按现有规则保留的旧图）、`manifest.json`
（仅维护 manifest 的 `cases` / `latest`；`flow` 不用 manifest，旧文件按无关文件删）以及
这些产物对应的 `images/` 现场图；非绘图杂项递归删除，不跟随符号链接/目录联接。
只读预览（`--list*` / `--telemetry-only`）与 `cases --no-prune` 不清理，自定义
`--out` / `--outdir` 保持现状不清空。

`clear_artifacts()` 仍是 `--clean-flow` 的显式整清（只清指定目录里的绘图产物；`explore-csv`
落在同目录的 `.log` 是输入，不删），由 `flow_cases` 对外 re-export，语义未变。
"""

from __future__ import annotations

import contextlib
import logging
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parents[4])
DEFAULT_OUTDIR = str(Path(REPO_ROOT) / "temp" / "flow")

MANIFEST_NAME = "manifest.json"
# 现场图的子目录名（`cases/scene.py` 往这里复制遥测/日志包里的失败现场图）。
SCENE_DIR = "images"
# 绘图产物后缀：`explore-csv` 会往同一目录写 `<csv 名>.log`（那是**输入**），不能删
ARTIFACT_SUFFIXES = (".png", ".mmd")

log = logging.getLogger("tools.drawing.outdir")


@dataclass(frozen=True)
class CleanupResult:
    """`reconcile_outdir()` 的删除计数，供调用方打汇总日志。"""

    files: int = 0
    dirs: int = 0


def is_default_outdir(outdir: str | os.PathLike[str] | None) -> bool:
    """`outdir` 是否指向默认产出目录；`None`（没给）也按默认目录算。"""
    if outdir is None:
        return True
    try:
        candidate = os.path.normcase(os.path.realpath(os.fspath(outdir)))
        default = os.path.normcase(os.path.realpath(DEFAULT_OUTDIR))
    except (OSError, TypeError, ValueError):
        return False
    return candidate == default


def should_reconcile_default_outdir(
    outdir: str | os.PathLike[str] | None, *, keep_old: bool = False
) -> bool:
    """画完后是否对默认产出目录做本轮对账。

    约定：输出到默认 `temp/flow` 时，`flow` / `cases` / `latest` 画完后保留本轮产物、输入
    与对应现场图，其余绘图缓存；`--outdir` 指向别处不清、`keep_old`（`cases --no-prune`）显式
    要求保留旧产物时也不清。只读预览（`--list*` / `--telemetry-only`）由调用方先排除。
    """
    if keep_old:
        return False
    return is_default_outdir(outdir)


def _is_link(path: Path) -> bool:
    """符号链接或目录联接（junction）——两者都不能跟进去删。"""
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction and is_junction(path))


def _make_writable(path: Path) -> None:
    """清掉只读位：Windows 上带只读位的文件/目录删不掉，报的是"拒绝访问"。

    目录再补执行位，否则 POSIX 上只读目录 chmod 后连遍历都进不去。
    """
    with contextlib.suppress(OSError):
        current = stat.S_IMODE(path.stat().st_mode)
        extra = stat.S_IRUSR | stat.S_IWUSR
        if path.is_dir() and not _is_link(path):
            extra |= stat.S_IXUSR
        path.chmod(current | extra)


def _remove_link(path: Path) -> None:
    """只删除符号链接/目录联接本身，不进入它指向的目标。

    Windows 的 junction 用 `os.unlink` 能删；目录符号链接在部分版本上会拒绝
    `unlink`，此时退回 `os.rmdir`。两条都失败时保留 `unlink` 的异常，便于上层
    提示真正的原因。
    """
    try:
        os.unlink(path)
    except OSError as unlink_error:
        try:
            os.rmdir(path)
        except OSError:
            raise unlink_error from None


def _rel(path: Path, root: Path) -> str:
    try:
        return os.path.relpath(path, root)
    except ValueError:
        return str(path)


@dataclass
class _Tally:
    files: int = 0
    dirs: int = 0


def _delete_file(path: Path, root: Path, tally: _Tally, reason: str) -> bool:
    try:
        _make_writable(path)
        os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError as exc:
        log.warning("提示：删不掉 %s（%s），本次跳过", path, exc)
        return False
    tally.files += 1
    log.info("清理无关文件（%s）：%s", reason, _rel(path, root))
    return True


def _delete_link(path: Path, root: Path, tally: _Tally, reason: str) -> bool:
    try:
        _remove_link(path)
    except FileNotFoundError:
        return True
    except OSError as exc:
        log.warning("提示：删不掉链接 %s（%s），本次跳过", path, exc)
        return False
    tally.files += 1
    log.info("清理无关链接（%s）：%s", reason, _rel(path, root))
    return True


def _delete_dir(path: Path, root: Path, tally: _Tally, reason: str) -> bool:
    _make_writable(path)
    try:
        os.rmdir(path)
    except FileNotFoundError:
        return True
    except OSError as exc:
        log.warning("提示：删不掉目录 %s（%s），本次跳过", path, exc)
        return False
    tally.dirs += 1
    log.info("清理无关目录（%s）：%s", reason, _rel(path, root))
    return True


def _remove_tree(path: Path, root: Path, tally: _Tally, *, label: str, inner: str) -> bool:
    """递归删掉目录 `path`，不跟随链接；全部删干净返回 True。

    `label` 是顶层目录的删除原因，`inner` 是内部条目的删除原因。删不掉只 warning 并
    继续删能删的；子项失败时父目录不再 rmdir（否则只报一条 ENOTEMPTY 掩盖真正原因）。
    """
    if _is_link(path):
        return _delete_link(path, root, tally, label)
    _make_writable(path)
    try:
        entries = list(os.scandir(path))
    except FileNotFoundError:
        return True
    except OSError as exc:
        log.warning("提示：删不掉目录 %s（%s），本次跳过", path, exc)
        return False
    ok = True
    for entry in entries:
        child = Path(entry.path)
        try:
            if _is_link(child):
                child_ok = _delete_link(child, root, tally, inner)
            elif entry.is_dir(follow_symlinks=False):
                child_ok = _remove_tree(child, root, tally, label=inner, inner=inner)
            else:
                child_ok = _delete_file(child, root, tally, inner)
        except RecursionError:
            # 目录层级超过解释器递归上限时不带 traceback 退出；记成这一项删不掉。
            log.warning("提示：目录层级过深，删不掉 %s，本次跳过", child)
            child_ok = False
        if not child_ok:
            ok = False
    if not ok:
        return False
    return _delete_dir(path, root, tally, label)


def _protected_top_levels(
    outdir: Path, keep_paths: Iterable[str | os.PathLike[str] | None]
) -> set[str]:
    """本轮输入位于 `outdir` 内时，返回要整棵保留的顶层名字（`normcase` 后的键）。

    输入就是 `outdir` 本身或位于其外：不保护（安全跳过）。同时按逻辑路径与
    `realpath` 各判一次，`--outdir` 是链接、或输入经不同写法传入时也能认出。
    """
    try:
        out_abs = os.path.normcase(os.path.abspath(os.fspath(outdir)))
        out_real = os.path.normcase(os.path.realpath(os.fspath(outdir)))
    except (OSError, TypeError, ValueError):
        return set()
    protected: set[str] = set()
    for raw in keep_paths:
        if raw is None:
            continue
        try:
            text = os.fspath(raw)
        except TypeError:
            continue
        if not text:
            continue
        try:
            pairs = (
                (out_abs, os.path.normcase(os.path.abspath(text))),
                (out_real, os.path.normcase(os.path.realpath(text))),
            )
        except (OSError, TypeError, ValueError):
            continue
        for base, candidate in pairs:
            try:
                if os.path.commonpath([base, candidate]) != base:
                    continue
            except ValueError:
                continue
            if candidate == base:
                continue
            rel = os.path.relpath(candidate, base)
            top = rel.split(os.sep, 1)[0]
            if top and top not in (".", ".."):
                protected.add(os.path.normcase(top))
    return protected


def _input_covers_outdir(
    outdir: Path, keep_paths: Iterable[str | os.PathLike[str] | None]
) -> bool:
    """是否有输入路径等于 `outdir` 或是它的祖先；这种输入下整目录清理会动到输入子树。"""
    try:
        out_abs = os.path.normcase(os.path.abspath(os.fspath(outdir)))
        out_real = os.path.normcase(os.path.realpath(os.fspath(outdir)))
    except (OSError, TypeError, ValueError):
        return False
    for raw in keep_paths:
        if raw is None:
            continue
        try:
            text = os.fspath(raw)
        except TypeError:
            continue
        if not text:
            continue
        try:
            pairs = (
                (out_abs, os.path.normcase(os.path.abspath(text))),
                (out_real, os.path.normcase(os.path.realpath(text))),
            )
        except (OSError, TypeError, ValueError):
            continue
        for base, candidate in pairs:
            try:
                if os.path.commonpath([base, candidate]) == candidate:
                    return True
            except ValueError:
                continue
    return False


def _stem_matches(key: str, stems: list[str]) -> bool:
    """`key`（`normcase` 后的文件名）是否命中某个输出 PNG stem 的现场图命名。"""
    if not key.endswith(".png"):
        return False
    for stem in stems:
        if not key.startswith(stem):
            continue
        rest = key[len(stem) :]
        if rest == ".png" or (rest.startswith(("_", "-")) and rest.endswith(".png")):
            return True
    return False


def _keep_scene_name(key: str, image_keys: set[str], stems: list[str]) -> bool:
    return key in image_keys or _stem_matches(key, stems)


def _reconcile_scene(
    scene: Path,
    root: Path,
    tally: _Tally,
    *,
    image_keys: set[str],
    stems: list[str],
    deleted_images: list[str],
) -> None:
    """清理 `images/`：保留本轮确认的图与匹配 keep_stems 的图，未知文件/子目录删掉。"""
    try:
        names = sorted(os.listdir(scene))
    except OSError as exc:
        log.warning("提示：读不了现场图目录 %s（%s），本次跳过", scene, exc)
        return
    for name in names:
        path = scene / name
        key = os.path.normcase(name)
        if _is_link(path):
            if _keep_scene_name(key, image_keys, stems):
                continue
            if _delete_link(path, root, tally, "旧现场图（不在本轮保留集合内）"):
                deleted_images.append(name)
            continue
        if path.is_dir():
            _remove_tree(
                path, root, tally, label="images 下未知子目录", inner="images 下未知子目录内"
            )
            continue
        if _keep_scene_name(key, image_keys, stems):
            continue
        if is_default_outdir(root) and path.suffix.lower() in ('.png', '.jpg', '.jpeg'):
            continue  # 缓存移动失败，保留原件
        if _delete_file(path, root, tally, "旧现场图（不在本轮保留集合内）"):
            deleted_images.append(name)
    try:
        remaining = os.listdir(scene)
    except OSError:
        return
    if not remaining:
        _delete_dir(scene, root, tally, "现场图目录已清空")


def _sync_manifest(
    manifest: dict,
    root: Path,
    deleted_top: list[str],
    deleted_images: list[str],
) -> None:
    """让 manifest 记录与清理后的磁盘一致：删掉被删/已不在盘上的那几条。"""
    cases = manifest.get("cases")
    if isinstance(cases, dict):
        for name in deleted_top:
            cases.pop(name, None)
            if name.lower().endswith(".mmd"):
                record = cases.get(os.path.splitext(name)[0] + ".png")
                if isinstance(record, dict) and isinstance(record.get("mermaid"), str):
                    record["mermaid"] = None
        for name in list(cases):
            if os.path.basename(name) != name:
                continue
            if not os.path.isfile(os.path.join(root, name)):
                cases.pop(name, None)
    images = manifest.get("images")
    if isinstance(images, dict):
        scene = os.path.join(root, SCENE_DIR)
        for name in deleted_images:
            images.pop(name, None)
        for name in list(images):
            if os.path.basename(name) != name:
                continue
            if not os.path.isfile(os.path.join(scene, name)):
                images.pop(name, None)


def reconcile_outdir(
    outdir: str | os.PathLike[str],
    *,
    keep_files: Iterable[str] = (),
    keep_images: Iterable[str] = (),
    keep_stems: Iterable[str] = (),
    keep_paths: Iterable[str | os.PathLike[str] | None] = (),
    manifest: dict | None = None,
) -> CleanupResult:
    """按本轮对账清理 `outdir`：保留输入/产物/现场图，缓存旧图，删除其余杂项。

    参数：

    * `keep_files`：顶层要保留的文件名（PNG、`.mmd` 等；调用方按需传入）；
    * `keep_images`：`images/` 下按名字保留的现场图；
    * `keep_stems`：按输出 PNG 的 stem 保留现场图（`<stem>.png`、`<stem>_*.png`、
      `<stem>-*.png`），给 `flow` / `latest` 兜住跳过或未拿到名字的图；
    * `keep_paths`：本轮输入路径。位于 `outdir` 内的输入保留其所在顶层文件/目录
      （目录整棵保留，不进入）；输入就是 `outdir` 本身或是它的祖先时**整次清理直接跳过**
      （删目录会动到输入子树）；输入位于其外时不保护；
    * `manifest`：非 `None` 时保留 `manifest.json`，并同步删掉被删/已不在盘上的
      `manifest["cases"]` / `manifest["images"]` 记录；为 `None` 时 `manifest.json`
      按无关文件删除（`flow` 不使用 manifest）。

    递归删除不跟随符号链接/目录联接（链接本身删除、目标不动）；只读位先清掉；删不掉
    只 warning 不抛出。`images/` 清空后若没有保留项也没有受保护输入，空目录一并删掉。
    返回实际删掉的 `CleanupResult(files, dirs)`；符号链接按一项文件计数。
    """
    root = Path(outdir)
    if not root.is_dir():
        return CleanupResult()
    paths = tuple(keep_paths)
    if _input_covers_outdir(root, paths):
        log.info(
            "提示：本轮输入就是或包含输出目录 %s，跳过默认目录清理（避免删掉输入）", root
        )
        return CleanupResult()
    file_keys = {
        os.path.normcase(os.path.basename(str(name))) for name in keep_files if str(name)
    }
    image_keys = {
        os.path.normcase(os.path.basename(str(name)))
        for name in keep_images
        if str(name)
    }
    stems = [os.path.normcase(str(stem)) for stem in keep_stems if str(stem)]
    protected = _protected_top_levels(root, paths)
    keep_manifest = manifest is not None
    manifest_key = os.path.normcase(MANIFEST_NAME)
    scene_key = os.path.normcase(SCENE_DIR)
    tally = _Tally()
    deleted_top: list[str] = []
    deleted_images: list[str] = []

    try:
        top_names = sorted(os.listdir(root))
    except OSError as exc:
        log.warning("提示：读不了输出目录 %s（%s），跳过清理", root, exc)
        return CleanupResult()

    if is_default_outdir(root):
        from .cache import archive

        moved = archive(root, top_names, manifest, file_keys | protected,
                        image_keys, stems, scene_key in protected)
        tally.files += moved
        # 移动失败也不能回退到直接删除。
        file_keys.update(os.path.normcase(n) for n in top_names
                         if n.lower().endswith(ARTIFACT_SUFFIXES)
                         and not _is_link(root / n) and (root / n).is_file())

    for name in top_names:
        path = root / name
        key = os.path.normcase(name)
        if not os.path.lexists(path):
            continue
        if key in protected:
            log.debug("保留本轮输入：%s", name)
            continue
        if _is_link(path):
            if key in file_keys or (keep_manifest and key == manifest_key):
                continue
            if _delete_link(path, root, tally, "不在本轮保留集合内"):
                deleted_top.append(name)
            continue
        if path.is_dir():
            if key == scene_key:
                _reconcile_scene(
                    path,
                    root,
                    tally,
                    image_keys=image_keys,
                    stems=stems,
                    deleted_images=deleted_images,
                )
                continue
            _remove_tree(path, root, tally, label="未知子目录", inner="未知子目录内")
            continue
        if key in file_keys or (keep_manifest and key == manifest_key):
            continue
        reason = (
            "旧 manifest（flow 不使用 manifest）"
            if not keep_manifest and key == manifest_key
            else "不在本轮保留集合内"
        )
        if _delete_file(path, root, tally, reason):
            deleted_top.append(name)

    if manifest is not None:
        _sync_manifest(manifest, root, deleted_top, deleted_images)
    return CleanupResult(files=tally.files, dirs=tally.dirs)


def clear_artifacts(outdir: str) -> int:
    """清掉输出目录里本工具的绘图产物（`*.png` / `*.mmd` / `manifest.json`），返回删掉的文件数。

    仅 `cases --telemetry-bulk --clean-flow` 的显式整清使用（自定义目录或默认目录都可）；
    默认目录绘制后的常规清理走 `reconcile_outdir()`。同目录的 `images/`（现场图）一起清：
    manifest 都清了，记录一没就再没人认得出那些图。**不删**：`explore-csv` 落在同目录的
    `<csv 名>.log`（那是输入）、其它子目录、其它扩展名。单个文件删不掉只警告，不阻断本次绘制。
    """
    removed = 0
    try:
        names = sorted(os.listdir(outdir))
    except OSError:
        return 0
    for name in names:
        path = os.path.join(outdir, name)
        if not os.path.isfile(path):
            continue
        if name != MANIFEST_NAME and not name.lower().endswith(ARTIFACT_SUFFIXES):
            continue
        try:
            os.remove(path)
            removed += 1
        except OSError as exc:
            log.warning("提示：清不掉旧产物 %s（%s），本次仍会继续画", path, exc)
    scene = os.path.join(outdir, SCENE_DIR)
    try:
        scene_names = sorted(os.listdir(scene))
    except OSError:
        return removed
    for name in scene_names:
        path = os.path.join(scene, name)
        if not os.path.isfile(path) or not name.lower().endswith(".png"):
            continue
        try:
            os.remove(path)
            removed += 1
        except OSError as exc:
            log.warning("提示：清不掉旧现场图 %s（%s），本次仍会继续画", path, exc)
    return removed
