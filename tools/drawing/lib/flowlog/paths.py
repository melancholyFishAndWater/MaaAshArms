"""仓库根、默认产出目录与绘图产物清理。

包内文件在 `tools/drawing/lib/flowlog/`，所以仓库根是上溯四级；产出默认落到
`<仓库根>/temp/flow`，不写到日志旁边。改目录层级要同步改 `parents[N]`，
`check_python.py` 的 repo-root 检查会拦级数不符。

`clear_artifacts()` 同时给 `flow`（使用默认目录时每次绘制前清空）与
`cases --telemetry-bulk --clean-flow` 用：只删本工具的绘图产物；`explore-csv` 落在
同目录的 `.log` 是输入，不能删。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parents[4])
DEFAULT_OUTDIR = str(Path(REPO_ROOT) / "temp" / "flow")

MANIFEST_NAME = "manifest.json"
# 现场图的子目录名（`cases/scene.py` 往这里复制遥测/日志包里的失败现场图）。
SCENE_DIR = "images"
# 绘图产物后缀：`explore-csv` 会往同一目录写 `<csv 名>.log`（那是**输入**），不能删
ARTIFACT_SUFFIXES = (".png", ".mmd")

log = logging.getLogger("tools.drawing.outdir")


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


def should_clear_default_outdir(
    outdir: str | os.PathLike[str] | None, *, keep_old: bool = False
) -> bool:
    """绘制前是否要清空默认产出目录。

    约定：输出到默认 `temp/flow` 时先尝试清空旧绘图产物（`flow` / `cases` / `latest`
    都按这条）；`--outdir` 指向别处不清空，`keep_old`（`--no-prune`）显式要求保留旧产物时
    也不清空。只读预览（`--list*` / `--telemetry-only`）由调用方先排除。
    """
    if keep_old:
        return False
    return is_default_outdir(outdir)


def clear_artifacts(outdir: str) -> int:
    """清掉输出目录里本工具的绘图产物（`*.png` / `*.mmd` / `manifest.json`），返回删掉的文件数。

    `flow` 在默认目录 `temp/flow` 下每次绘制前调用；`cases --telemetry-bulk --clean-flow`
    也用它整目录重画。同目录的 `images/`（现场图）一起清：manifest 都清了，记录一没就
    再没人认得出那些图。**不删**：`explore-csv` 落在同目录的 `<csv 名>.log`（那是输入）、
    其它子目录、其它扩展名。单个文件删不掉只警告，不阻断本次绘制。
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
