"""默认输出目录的离线绘图缓存。按输入/选项分槽，复用仍由渲染器的轨迹判定。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from uuid import uuid4

from .paths import (
    MANIFEST_NAME,
    SCENE_DIR,
    _is_link,
    _keep_scene_name,
    is_default_outdir,
)
from .trace import options_payload, stage_digest

log = logging.getLogger("tools.drawing.cache")


def _read(path: Path) -> dict:
    try:
        if _is_link(path):
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, data: dict) -> None:
    tmp = path.with_name(uuid4().hex + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _base(root: Path) -> Path:
    cache = root.resolve().with_name("flow-cache")
    if _is_link(cache) or cache == root.resolve():
        raise OSError(f"不安全的缓存目录：{cache}")
    return cache


def _slot(root: Path, key: str) -> Path:
    slot = _base(root) / stage_digest(key)
    if _is_link(slot):
        raise OSError(f"缓存子目录是链接：{slot}")
    return slot


def _key(record: dict) -> str:
    stages = record.get("trace_stages") or {}
    if not isinstance(stages, dict):
        return ""
    if stages.get("card"):
        return "card:" + stage_digest(record.get("fingerprint"))
    if stages.get("input") and stages.get("options"):
        kind = 'single' if record.get('origin') == 'flow' else 'case'
        return f"{kind}:{stages['input']}:{stages['options']}"
    return ""


def flow_key(extra: dict, options, *, single: bool = False) -> str:
    kind = 'single' if single else 'case'
    return f"{kind}:{stage_digest(extra['input'])}:{stage_digest(options_payload(options))}"


def single_trace(path: str, options) -> dict:
    # 单图不依赖 cases；仓库状态和解析实现变化时走数据步比较。
    with open(path, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    folder = Path(__file__).parent
    impl = hashlib.sha256()
    for name in ("layout", "paint", "draw", "media", "render", "model", "constants"):
        impl.update((folder / (name + ".py")).read_bytes())
    return {
        "code": {"raster_impl": impl.hexdigest(), "parse_impl": "flow"},
        "repo": uuid4().hex,  # 单图没有 repo_state，禁止跳过解析与过时检查
        "input": {
            "log": digest,
            "source": os.path.abspath(path),
            "vision": options.vision,
            "on_error": options.on_error,
        },
    }


def remember_single(root: Path, record: dict) -> None:
    try:
        cache = _base(root)
        cache.mkdir(parents=True, exist_ok=True)
        record["size"] = (root / record["name"]).stat().st_size
        _save(cache / "active.json", record)
    except OSError as exc:
        log.warning("不能记录单图缓存：%s", exc)


def _safe(name: object) -> bool:
    return (
        isinstance(name, str)
        and Path(name).name == name
        and name.lower().endswith(".png")
        and ":" not in name
    )


def _move(src: Path, dst: Path) -> None:
    if _is_link(src) or _is_link(dst.parent) or _is_link(dst):
        raise OSError(f"缓存不跟随链接：{src} → {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.replace(dst)


def archive(
    root: Path,
    names: list[str],
    manifest: dict | None,
    keep: set[str],
    images: set[str],
    stems: list[str],
    protected_scene: bool,
) -> int:
    """每张图独立保存元数据；无轨迹的旧文件只归档，不按名字猜命中。"""
    moved = 0
    scene = root / SCENE_DIR
    try:
        cache = _base(root)
        active = _read(cache / "active.json")
        entries = manifest if manifest is not None else _read(root / MANIFEST_NAME)
        cases = entries.get("cases") or {}
        records = entries.get("images") or {}
        scenes = (
            []
            if protected_scene or _is_link(scene) or not scene.is_dir()
            else list(scene.iterdir())
        )
    except OSError as exc:
        log.warning("缓存不可用，保留绘图：%s", exc)
        return 0
    for name in sorted(names, key=len, reverse=True):
        png = root / name
        if (
            not _safe(name)
            or os.path.normcase(name) in keep
            or _is_link(png)
            or not png.is_file()
        ):
            continue
        record = cases.get(name) if isinstance(cases, dict) else None
        if not isinstance(record, dict):
            record = active if active.get("name") == name else {}
        key = _key(record) or uuid4().hex
        try:
            slot = _slot(root, key)
            slot.mkdir(parents=True, exist_ok=True)
            # 缓存覆盖中途退出时，不允许旧索引指向新文件。
            index = slot / "record.json"
            index.unlink(missing_ok=True)
            meta = {
                "name": name,
                "record": record,
                "images": {},
                "size": png.stat().st_size,
            }
            mmd = png.with_suffix(".mmd")
            if (
                os.path.normcase(mmd.name) not in keep
                and mmd.is_file()
                and not _is_link(mmd)
            ):
                _move(mmd, slot / "graph.mmd")
                meta["mermaid"] = True
                moved += 1
            for item in scenes:
                if (
                    _is_link(item)
                    or not item.is_file()
                    or _keep_scene_name(os.path.normcase(item.name), images, stems)
                ):
                    continue
                info = records.get(item.name) if isinstance(records, dict) else None
                info = info if isinstance(info, dict) else {}
                if not (
                    _keep_scene_name(item.name, set(), [png.stem])
                    or (record.get("issue") and info.get("issue") == record["issue"])
                ):
                    continue
                _move(item, slot / SCENE_DIR / item.name)
                meta["images"][item.name] = info
                moved += 1
            _move(png, slot / "graph.png")
            moved += 1
            _save(index, meta)
            log.info("缓存旧图：%s → %s", name, slot)
        except OSError as exc:
            log.warning("缓存 %s 失败，保留未移动文件：%s", name, exc)
    # 未配对的边文件、旧现场图也只移走，不当成可复用图。
    leftovers = [
        root / n
        for n in names
        if n.lower().endswith(".mmd") and os.path.normcase(n) not in keep
    ]
    leftovers += [
        p
        for p in scenes
        if not _keep_scene_name(os.path.normcase(p.name), images, stems)
    ]
    for item in leftovers:
        if (
            _is_link(item)
            or not item.is_file()
            or item.suffix.lower() not in (".png", ".jpg", ".jpeg", ".mmd")
        ):
            continue
        try:
            _move(item, cache / (uuid4().hex + item.suffix))
            moved += 1
        except OSError as exc:
            log.warning("缓存 %s 失败：%s", item, exc)
    return moved


def lookup(outdir: str, key: str, mermaid: bool) -> tuple[Path, dict] | None:
    if not is_default_outdir(outdir):
        return None
    try:
        root = Path(outdir)
        if key.startswith("single:"):
            active = _read(_base(root) / "active.json")
            if _key(active) == key and _safe(active.get("name")):
                file = root / active["name"]
                if (
                    not _is_link(file)
                    and file.is_file()
                    and file.stat().st_size == active.get("size")
                    and (not mermaid or file.with_suffix(".mmd").is_file())
                ):
                    return file, dict(name=file.name, record=active, images={})
        slot = _slot(root, key)
        meta = _read(slot / "record.json")
        record = meta.get("record")
        if (
            not isinstance(record, dict)
            or _key(record) != key
            or not _safe(meta.get("name"))
        ):
            return None
        png = slot / "graph.png"
        if (
            _is_link(png)
            or not png.is_file()
            or not png.stat().st_size
            or png.stat().st_size != meta.get("size")
        ):
            return None
        mmd = slot / "graph.mmd"
        if mermaid and (not meta.get("mermaid") or _is_link(mmd) or not mmd.is_file()):
            return None
        if not isinstance(meta.get("images"), dict) or _is_link(slot / SCENE_DIR):
            return None
        for n in meta["images"]:
            if (
                not _safe(n)
                or _is_link(slot / SCENE_DIR / n)
                or not (slot / SCENE_DIR / n).is_file()
            ):
                return None
        if record.get("origin") == "flow" and (root / meta["name"]).exists():
            return None
        return png, meta
    except OSError:
        return None


def restore(
    hit: tuple[Path, dict], outdir: str, name: str, manifest: dict | None, mermaid: bool
) -> dict:
    """仅在渲染器已经确认跳过后调用。主图最后移动，失败时还可重新绘制。"""
    png, meta = hit
    root = Path(outdir)
    if not _safe(name) or not is_default_outdir(root):
        raise OSError("恢复目标不是默认目录绘图")
    target = root / name
    mmd = target.with_suffix(".mmd")
    record = dict(
        meta["record"], path=str(target), mermaid=str(mmd) if mermaid else None
    )
    if png == target:
        log.info("当前图未变，跳过绘制：%s", target)
        return record
    if mermaid:
        _move(png.with_suffix(".mmd"), mmd)
    for n, info in meta["images"].items():
        _move(png.parent / SCENE_DIR / n, root / SCENE_DIR / n)
        if manifest is not None and info:
            manifest.setdefault("images", {})[n] = info
    _move(png, target)
    if manifest is not None:
        manifest["cases"][name] = record
    log.info("缓存命中，移回并跳过绘制：%s", target)
    return record
