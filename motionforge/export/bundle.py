"""Portable MotionForge project bundles (Collect Files: full & light + relink)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
import tempfile
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable, Literal

from motionforge.core.font_registry import FontRegistry
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec
from motionforge.schema.project import resolve_asset
from motionforge.studio import source_library
from motionforge.versions import valid_name, version_name, versions

BUNDLE_FORMAT = "motionforge-bundle"
BUNDLE_VERSION = "1.0"
CHUNK_SIZE = 8 * 1024 * 1024
HASH_CHUNK = 1024 * 1024

STORED_SUFFIXES = frozenset({
    ".mp4", ".mov", ".mxf", ".mts", ".mkv", ".avi", ".webm",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".tiff",
    ".mp3", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".glb",
})

METADATA_FILES = (
    "00-brief.md",
    "task.json",
    "02-work/source-bin.json",
    "02-work/interview.json",
    "02-work/intake.json",
    "02-work/shot-plan.json",
    "02-work/review.json",
)

_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_GUIDE = """MotionForge 跨机工程包（MODE_LABEL）
==================================

解包到另一台装有 MotionForge 的电脑：
  python -m motionforge unpack "<本压缩包路径>"

指定目标任务目录或新任务名：
  python -m motionforge unpack "<本压缩包路径>" --dest "<tasks目录>" --name "<任务名>"

LIGHT_SECTION
说明：
- 本工程包包含工程描述、素材、LUT 与字体，可在目标电脑离线校验与打开。
- 源工程文件未被修改；解包后会生成独立的任务目录。
"""

_LIGHT_GUIDE = """轻量包不含超大相机原片，解包后如需连接原片目录，可一步重连或随时补连：
  python -m motionforge unpack "<本压缩包路径>" --relink "<原片根目录>"
  python -m motionforge relink "<解包后的任务目录>" --source-root "<原片根目录>"

"""


def head_tail_sha256(path: Path, chunk: int = HASH_CHUNK) -> str:
    """Hash first and last `chunk` bytes (or full content if <= 2 * chunk)."""
    digest = hashlib.sha256()
    size = path.stat().st_size
    with path.open("rb") as stream:
        if size <= chunk * 2:
            while block := stream.read(chunk):
                digest.update(block)
        else:
            digest.update(stream.read(chunk))
            stream.seek(size - chunk)
            digest.update(stream.read(chunk))
    return digest.hexdigest()


def source_key_for(path: Path) -> str:
    """Compute the exact sourceKey convention used by source_library.original_files."""
    return hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:24]


def _safe_zip_member(name: str) -> PurePosixPath:
    if "\x00" in name:
        raise ValueError(f"压缩包包含非法路径字符：{name!r}")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or PureWindowsPath(normalized).anchor:
        raise ValueError(f"压缩包包含绝对路径或盘符：{name!r}")
    trimmed = normalized.rstrip("/")
    if not trimmed:
        raise ValueError(f"压缩包包含空路径条目：{name!r}")
    parts = trimmed.split("/")
    if any(not part or part in {".", ".."} or ":" in part for part in parts):
        raise ValueError(f"压缩包包含越界或非法路径：{name!r}")
    return PurePosixPath(*parts)


def _safe_task_name(name: str) -> str:
    cleaned = name.strip().rstrip(". ")
    if not cleaned or cleaned in {".", ".."} or _INVALID_NAME.search(cleaned) or PureWindowsPath(cleaned).is_reserved():
        raise ValueError(f"无效的任务目录名：{name!r}")
    return cleaned


def _task_and_project_roots(location: Path) -> tuple[Path, Path, Path]:
    resolved = location.resolve()
    spec = resolved / "spec.json" if resolved.is_dir() else resolved
    if not spec.is_file():
        raise FileNotFoundError(f"找不到工程文件：{spec}")
    project_root = spec.parent.resolve()
    task_root = project_root.parent if project_root.name.casefold() == "project" else project_root
    return task_root, project_root, spec


def _deleted_version_names(project_root: Path) -> set[str]:
    file = project_root / ".deleted-versions.json"
    if not file.is_file():
        return set()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, list):
        return set()
    return {item for item in data if isinstance(item, str) and (not item or valid_name(item))}


def _unique_arcname(desired: str, used: set[str]) -> str:
    candidate = desired
    path = PurePosixPath(desired)
    stem, suffix, parent = path.stem, path.suffix, path.parent
    index = 1
    while candidate.casefold() in used:
        filename = f"{stem}-{index}{suffix}"
        candidate = (parent / filename).as_posix() if parent.as_posix() != "." else filename
        index += 1
    used.add(candidate.casefold())
    return candidate


def _collect_spec_asset_paths(doc: dict) -> tuple[set[str], set[str], set[str]]:
    """Return (project_relative_files, source_keys, glb_digests) referenced by a spec dict."""
    rel_files: set[str] = set()
    source_keys: set[str] = set()
    glb_digests: set[str] = set()

    for asset in doc.get("assets", {}).values():
        if not isinstance(asset, dict):
            continue
        for field in ("src", "inputLut", "cameraSync"):
            val = asset.get(field)
            if isinstance(val, str) and val:
                rel_files.add(val)
        key = asset.get("sourceKey")
        if isinstance(key, str) and key:
            source_keys.add(key)

    for comp in doc.get("compositions", {}).values():
        if not isinstance(comp, dict):
            continue
        for layer in comp.get("layers", []):
            if not isinstance(layer, dict):
                continue
            grade = layer.get("grade")
            if isinstance(grade, dict):
                lut = grade.get("inputLut")
                if isinstance(lut, str) and lut:
                    rel_files.add(lut)

    for adj in doc.get("adjustments", []):
        if isinstance(adj, dict):
            lut = adj.get("lut")
            if isinstance(lut, str) and lut:
                rel_files.add(lut)

    for scene in doc.get("scenes3d", {}).values():
        if not isinstance(scene, dict):
            continue
        for obj in scene.get("objects", []):
            if isinstance(obj, dict) and isinstance(obj.get("model"), str):
                glb_digests.add(obj["model"])

    return rel_files, source_keys, glb_digests


def _collect_specs_and_deps(
    spec_path: Path,
    *,
    mode: Literal["full", "light"],
    all_versions: bool,
    include_refs: bool,
):
    task_root, project_root, spec = _task_and_project_roots(spec_path)
    main_spec = project_root / "spec.json"

    target_specs: list[tuple[str, Path, str]] = []
    if all_versions and main_spec.is_file():
        deleted = _deleted_version_names(project_root)
        for vname, vpath in versions(main_spec):
            if vname in deleted:
                continue
            arc = f"project/{vpath.name}"
            target_specs.append((vname, vpath, arc))
    else:
        target_specs.append((version_name(spec), spec, "project/spec.json"))

    if not target_specs:
        raise ValueError("没有可打包的工程版本。")

    warnings: list[str] = []
    # Map archive path -> source Path (for disk files)
    files_to_pack: dict[str, Path] = {}
    # Map archive path -> UTF-8 bytes (for rewritten JSON/manifest/guide)
    memory_files: dict[str, bytes] = {}
    used_arcnames: set[str] = set()

    def add_file(arcname: str, src: Path):
        arc = PurePosixPath(arcname.replace("\\", "/")).as_posix()
        if arc in files_to_pack:
            return
        files_to_pack[arc] = src
        used_arcnames.add(arc.casefold())

    all_rel_files: set[str] = set()
    all_source_keys: set[str] = set()
    all_glb_digests: set[str] = set()

    # Deduplicate bundled external fonts by resolved source file path
    font_file_map: dict[Path, str] = {}
    bundled_fonts_meta: list[dict] = []
    rewritten_specs: list[dict] = []
    primary_title = ""

    for vname, vpath, arcname in target_specs:
        raw_doc = read_spec(vpath)
        project = Project.model_validate(raw_doc)
        if not primary_title:
            primary_title = project.meta.title
        doc = copy.deepcopy(raw_doc)
        registry = FontRegistry(project, project_root)

        rel_files, source_keys, glb_digests = _collect_spec_asset_paths(doc)
        all_rel_files.update(rel_files)
        all_source_keys.update(source_keys)
        all_glb_digests.update(glb_digests)

        # Bundle fonts (both full and light modes include fonts)
        for font_id, font_spec in project.fonts.items():
            font_doc = doc.get("fonts", {}).get(font_id)
            if not isinstance(font_doc, dict):
                continue
            if font_spec.subsetFile:
                all_rel_files.add(font_spec.subsetFile)
            if font_spec.file:
                all_rel_files.add(font_spec.file)
                continue
            face = registry.full_face(font_spec)
            if face is None or not face.path.is_file():
                warnings.append(f"字体未找到，已跳过内置：{font_id} ({font_spec.family})")
                continue
            resolved_face = face.path.resolve()
            if resolved_face.is_relative_to(project_root):
                rel = resolved_face.relative_to(project_root).as_posix()
                font_doc["file"] = rel
                if face.index:
                    font_doc["faceIndex"] = face.index
                all_rel_files.add(rel)
                continue
            if resolved_face not in font_file_map:
                desired = f"project/assets/fonts/{resolved_face.name}"
                font_arc = _unique_arcname(desired, used_arcnames)
                add_file(font_arc, resolved_face)
                rel_in_project = PurePosixPath(font_arc).relative_to("project").as_posix()
                font_file_map[resolved_face] = rel_in_project
                bundled_fonts_meta.append({
                    "fontId": font_id,
                    "family": font_spec.family,
                    "file": rel_in_project,
                    "faceIndex": face.index,
                    "aePostScriptName": font_spec.aePostScriptName or face.ae_name,
                })
            font_doc["file"] = font_file_map[resolved_face]
            if face.index:
                font_doc["faceIndex"] = face.index
            if not font_doc.get("aePostScriptName") and face.ae_name:
                font_doc["aePostScriptName"] = face.ae_name

        # Validate rewritten spec stays schema-compliant
        Project.model_validate(doc)
        memory_files[arcname] = (json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        used_arcnames.add(arcname.casefold())
        rewritten_specs.append({
            "version": vname,
            "path": arcname,
            "title": project.meta.title,
        })

    # Collect project-relative assets
    assets_count = 0
    for rel in sorted(all_rel_files):
        try:
            src = resolve_asset(project_root, rel)
        except (OSError, ValueError) as error:
            warnings.append(f"素材缺失，已跳过：{rel} ({error})")
            continue
        add_file(f"project/{PurePosixPath(rel.replace(chr(92), '/')).as_posix()}", src)
        assets_count += 1

    # Collect 3D GLB models referenced by scenes3d
    for digest in sorted(all_glb_digests):
        glb = project_root / "assets" / "three" / "models" / f"{digest}.glb"
        if glb.is_file() and glb.resolve().is_relative_to(project_root):
            add_file(f"project/assets/three/models/{digest}.glb", glb.resolve())
            assets_count += 1
        else:
            warnings.append(f"3D 模型缺失，已跳过：{digest}.glb")

    # Collect task metadata files
    for rel_meta in METADATA_FILES:
        candidate = task_root / rel_meta
        if candidate.is_file() and candidate.resolve().is_relative_to(task_root):
            add_file(rel_meta, candidate.resolve())

    # Collect manually imported source-bin assets
    bin_manifest = task_root / "02-work" / "source-bin.json"
    if bin_manifest.is_file():
        try:
            bin_data = json.loads(bin_manifest.read_text(encoding="utf-8"))
            imports = bin_data.get("imports", {}) if isinstance(bin_data, dict) else {}
            if isinstance(imports, dict):
                for key, filename in imports.items():
                    if not (isinstance(key, str) and isinstance(filename, str)):
                        continue
                    rel_bin = f"assets/bin/{key}/{filename}"
                    src = project_root / rel_bin
                    if not src.is_file() or not src.resolve().is_relative_to(project_root):
                        continue
                    if mode == "full" or rel_bin in all_rel_files or src.suffix.lower() not in {".mp4", ".mov", ".mxf", ".mts", ".mkv", ".avi", ".webm"}:
                        arc = f"project/{rel_bin}"
                        if arc not in files_to_pack:
                            add_file(arc, src.resolve())
                            assets_count += 1
        except (OSError, ValueError):
            warnings.append("无法解析 02-work/source-bin.json，跳过导入素材检查。")

    # Collect optional 01-ref/ directory
    if include_refs:
        ref_dir = task_root / "01-ref"
        if ref_dir.is_dir():
            for item in sorted(ref_dir.rglob("*")):
                if not item.is_file() or item.is_symlink():
                    continue
                rel_ref = item.relative_to(ref_dir)
                if any(part.startswith(".") for part in rel_ref.parts):
                    continue
                resolved = item.resolve()
                if resolved.is_relative_to(task_root):
                    add_file(f"01-ref/{rel_ref.as_posix()}", resolved)

    # Collect external camera originals referenced via sourceKey
    originals_meta: list[dict] = []
    originals_bundled = 0
    if all_source_keys:
        orig_lookup: dict[str, tuple[Path, str, str]] = {}
        if (task_root / "02-work" / "source-library.json").is_file():
            try:
                orig_lookup = source_library.original_files(main_spec if main_spec.is_file() else spec)
            except (OSError, ValueError) as error:
                warnings.append(f"原片目录不可用：{error}")
        for key in sorted(all_source_keys):
            found = orig_lookup.get(key)
            if not found:
                warnings.append(f"原片离线或未登记，无法计算校验信息：{key}")
                originals_meta.append({
                    "sourceKey": key,
                    "name": "",
                    "relative": "",
                    "size": None,
                    "headSha256": None,
                    "bundledPath": None,
                })
                continue
            orig_path, rel_posix, _kind = found
            stat_info = orig_path.stat()
            entry = {
                "sourceKey": key,
                "name": orig_path.name,
                "relative": rel_posix,
                "size": stat_info.st_size,
                "headSha256": head_tail_sha256(orig_path),
                "bundledPath": None,
            }
            if mode == "full":
                arc = _unique_arcname(f"originals/{rel_posix}", used_arcnames)
                add_file(arc, orig_path)
                entry["bundledPath"] = arc
                originals_bundled += 1
            originals_meta.append(entry)

    task_id = task_root.name
    manifest = {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_VERSION,
        "mode": mode,
        "taskId": task_id,
        "title": primary_title,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "allVersions": bool(all_versions and main_spec.is_file()),
        "specs": rewritten_specs,
        "bundledFonts": bundled_fonts_meta,
        "originals": originals_meta,
        "warnings": warnings,
    }
    memory_files["bundle-manifest.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    guide = (
        _GUIDE
        .replace("MODE_LABEL", "全量工程包" if mode == "full" else "轻量工程包 · 换机重连原片")
        .replace("LIGHT_SECTION", _LIGHT_GUIDE if mode == "light" else "")
    )
    memory_files["使用说明.txt"] = guide.encode("utf-8-sig")

    return {
        "manifest": manifest,
        "files": files_to_pack,
        "memory": memory_files,
        "assetsCount": assets_count,
        "fontsCount": len(font_file_map),
        "originalsCount": len(originals_meta),
        "originalsBundled": originals_bundled,
        "warnings": warnings,
    }


def _compression_for(arcname: str) -> int:
    suffix = PurePosixPath(arcname).suffix.lower()
    return zipfile.ZIP_STORED if suffix in STORED_SUFFIXES else zipfile.ZIP_DEFLATED


def pack_bundle(
    spec_path: Path,
    target: Path,
    *,
    mode: Literal["full", "light"] = "full",
    all_versions: bool = True,
    include_refs: bool = False,
    progress: Callable[..., None] | None = None,
    check_cancel: Callable[[], None] | None = None,
    before_publish: Callable[[], None] | None = None,
) -> dict:
    """Create a self-contained MotionForge bundle zip (full or light)."""
    if mode not in {"full", "light"}:
        raise ValueError(f"不支持的打包模式：{mode}")
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"目标文件已存在：{target}")

    def notify(phase: str, done: int | None = None, total: int | None = None):
        if progress is not None:
            progress(phase, done, total)

    def cancel_point():
        if check_cancel is not None:
            check_cancel()

    notify("rendering")
    collected = _collect_specs_and_deps(
        spec_path,
        mode=mode,
        all_versions=all_versions,
        include_refs=include_refs,
    )
    files: dict[str, Path] = collected["files"]
    memory: dict[str, bytes] = collected["memory"]

    total_bytes = sum(src.stat().st_size for src in files.values()) + sum(len(b) for b in memory.values())
    done_bytes = 0
    written: dict[str, tuple[int, int, int]] = {}

    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".mf-bundle-") as staging:
        pending = Path(staging) / "bundle.zip"
        with zipfile.ZipFile(pending, "w", allowZip64=True) as archive:
            for arcname in sorted(files):
                cancel_point()
                src = files[arcname]
                info = zipfile.ZipInfo(arcname)
                mtime = datetime.fromtimestamp(src.stat().st_mtime)
                info.date_time = (
                    max(1980, mtime.year), mtime.month, mtime.day,
                    mtime.hour, mtime.minute, mtime.second,
                )
                compress_type = _compression_for(arcname)
                info.compress_type = compress_type
                crc = 0
                size = 0
                open_kwargs = {"force_zip64": True}
                if compress_type == zipfile.ZIP_DEFLATED:
                    archive.compresslevel = 1
                with src.open("rb") as reader, archive.open(info, "w", **open_kwargs) as writer:
                    while block := reader.read(CHUNK_SIZE):
                        cancel_point()
                        crc = zlib.crc32(block, crc)
                        size += len(block)
                        writer.write(block)
                        done_bytes += len(block)
                        notify("rendering", min(done_bytes, total_bytes), max(1, total_bytes))
                written[arcname] = (compress_type, size, crc & 0xFFFFFFFF)

            notify("finalizing")
            for arcname in sorted(memory):
                cancel_point()
                data = memory[arcname]
                archive.writestr(arcname, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
                written[arcname] = (zipfile.ZIP_DEFLATED, len(data), zlib.crc32(data) & 0xFFFFFFFF)
                done_bytes += len(data)

        # Verify central directory, stored-media CRC/size from streaming write,
        # and fully decode deflated / small metadata entries without re-reading
        # multi-GB stored video streams off disk a second time.
        notify("verifying")
        with zipfile.ZipFile(pending, "r") as archive:
            entries = archive.infolist()
            if len(entries) != len(written):
                raise RuntimeError("工程包条目数量校验失败。")
            for idx, entry in enumerate(entries):
                cancel_point()
                notify("verifying", idx, max(1, len(entries)))
                expected = written.get(entry.filename)
                if expected is None:
                    raise RuntimeError(f"工程包出现未知条目：{entry.filename}")
                compress_type, size, crc = expected
                if entry.file_size != size or (entry.CRC & 0xFFFFFFFF) != crc:
                    raise RuntimeError(f"工程包条目校验失败：{entry.filename}")
                if compress_type != zipfile.ZIP_STORED or size <= 2 * 1024 * 1024:
                    with archive.open(entry, "r") as stream:
                        while stream.read(CHUNK_SIZE):
                            cancel_point()

        if before_publish is not None:
            before_publish()
        if target.exists():
            raise FileExistsError(f"打包期间出现同名文件：{target}")
        os.replace(pending, target)

    return {
        "output": str(target),
        "mode": mode,
        "specs": [entry["path"] for entry in collected["manifest"]["specs"]],
        "assetsCount": collected["assetsCount"],
        "fontsCount": collected["fontsCount"],
        "originalsCount": collected["originalsCount"],
        "originalsBundled": collected["originalsBundled"],
        "bytes": target.stat().st_size,
        "warnings": collected["warnings"],
    }


def _rewrite_source_keys(task_dir: Path, mapping: dict[str, str]) -> list[str]:
    if not mapping:
        return []
    project_root = task_dir / "project"
    updated_specs: list[str] = []
    if project_root.is_dir():
        candidates = []
        main = project_root / "spec.json"
        if main.is_file():
            candidates.append(main)
        candidates.extend(sorted(project_root.glob("spec.v-*.json")))
        for spec_file in candidates:
            doc = read_spec(spec_file)
            changed = False
            for asset in doc.get("assets", {}).values():
                if isinstance(asset, dict) and asset.get("sourceKey") in mapping:
                    new_key = mapping[asset["sourceKey"]]
                    if asset["sourceKey"] != new_key:
                        asset["sourceKey"] = new_key
                        changed = True
            if changed:
                Project.model_validate(doc)
                atomic_json(spec_file, doc)
                updated_specs.append(spec_file.name)

    bin_path = task_dir / "02-work" / "source-bin.json"
    if bin_path.is_file():
        try:
            bin_data = json.loads(bin_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bin_data = None
        if isinstance(bin_data, dict):
            changed = False
            locations = bin_data.get("locations")
            if isinstance(locations, dict):
                new_locations = {mapping.get(k, k): v for k, v in locations.items()}
                if new_locations != locations:
                    bin_data["locations"] = new_locations
                    changed = True
            removed = bin_data.get("removed")
            if isinstance(removed, list):
                new_removed = [mapping.get(k, k) for k in removed]
                if new_removed != removed:
                    bin_data["removed"] = new_removed
                    changed = True
            if changed:
                atomic_json(bin_path, bin_data)

    return updated_specs


def _index_source_root(root: Path) -> list[tuple[Path, str, int]]:
    exts = source_library._video | source_library._images | source_library._audio
    entries: list[tuple[Path, str, int]] = []
    for item in sorted(root.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        if item.suffix.lower() not in exts:
            continue
        resolved = item.resolve()
        if not resolved.is_relative_to(root):
            continue
        entries.append((resolved, item.relative_to(root).as_posix(), resolved.stat().st_size))
    return entries


def relink_project(
    project_or_task: Path,
    source_root: Path,
    *,
    manifest_path: Path | None = None,
) -> dict:
    """Relink external camera originals to a new directory and rewrite sourceKeys."""
    resolved = project_or_task.resolve()
    if resolved.is_file():
        task_dir = resolved.parent.parent if resolved.parent.name.casefold() == "project" else resolved.parent
    elif (resolved / "spec.json").is_file() and resolved.name.casefold() == "project":
        task_dir = resolved.parent
    else:
        task_dir = resolved
    if not task_dir.is_dir():
        raise FileNotFoundError(f"找不到任务目录：{task_dir}")

    mpath = manifest_path.resolve() if manifest_path else (task_dir / "02-work" / "bundle-manifest.json")
    if not mpath.is_file():
        raise FileNotFoundError(f"找不到工程包清单：{mpath}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    if manifest.get("format") != BUNDLE_FORMAT:
        raise ValueError("清单格式无效，不是 MotionForge 工程包。")

    src_root = source_root.resolve(strict=True)
    if not src_root.is_dir():
        raise ValueError(f"原片目录不存在：{src_root}")

    disk_files = _index_source_root(src_root)
    by_rel: dict[str, tuple[Path, int]] = {rel.casefold(): (p, sz) for p, rel, sz in disk_files}
    by_name: dict[str, list[tuple[Path, int]]] = {}
    by_size: dict[int, list[Path]] = {}
    for p, _rel, sz in disk_files:
        by_name.setdefault(p.name.casefold(), []).append((p, sz))
        by_size.setdefault(sz, []).append(p)

    hash_cache: dict[Path, str] = {}

    def file_hash(p: Path) -> str:
        if p not in hash_cache:
            hash_cache[p] = head_tail_sha256(p)
        return hash_cache[p]

    key_mapping: dict[str, str] = {}
    matched: list[dict] = []
    missing: list[dict] = []

    originals = manifest.get("originals", [])
    for entry in originals:
        old_key = entry.get("sourceKey")
        expected_rel = (entry.get("relative") or "").casefold()
        expected_name = (entry.get("name") or "").casefold()
        expected_size = entry.get("size")
        expected_hash = entry.get("headSha256")
        hit: Path | None = None
        strategy = ""

        # 1. Exact relative path + size + hash
        if expected_rel and expected_rel in by_rel and expected_size is not None and expected_hash:
            candidate, sz = by_rel[expected_rel]
            if sz == expected_size and file_hash(candidate) == expected_hash:
                hit, strategy = candidate, "relative"

        # 2. Same filename (case-insensitive) + size + hash
        if hit is None and expected_name and expected_size is not None and expected_hash:
            candidates = [p for p, sz in by_name.get(expected_name, []) if sz == expected_size and file_hash(p) == expected_hash]
            if len(candidates) >= 1:
                hit, strategy = candidates[0], "name+hash"

        # 3. Unique size + hash anywhere under source_root
        if hit is None and expected_size is not None and expected_hash:
            candidates = [p for p in by_size.get(expected_size, []) if file_hash(p) == expected_hash]
            if len(candidates) == 1:
                hit, strategy = candidates[0], "hash"

        if hit is None:
            missing.append({"sourceKey": old_key, "name": entry.get("name"), "relative": entry.get("relative")})
            continue

        new_key = source_key_for(hit)
        if old_key:
            key_mapping[old_key] = new_key
        entry["sourceKey"] = new_key
        matched.append({
            "oldKey": old_key,
            "newKey": new_key,
            "file": str(hit),
            "strategy": strategy,
        })

    atomic_json(task_dir / "02-work" / "source-library.json", {"root": str(src_root)})
    updated_specs = _rewrite_source_keys(task_dir, key_mapping)
    # Persist updated keys in bundle-manifest.json so subsequent relinks remain idempotent
    atomic_json(task_dir / "02-work" / "bundle-manifest.json", manifest)

    return {
        "taskDir": str(task_dir),
        "sourceRoot": str(src_root),
        "matched": matched,
        "missing": missing,
        "updatedSpecs": updated_specs,
    }


def _extract_bundle_safely(archive: zipfile.ZipFile, dest: Path):
    dest_resolved = dest.resolve()
    for info in archive.infolist():
        mode_bits = (info.external_attr >> 16)
        if stat.S_ISLNK(mode_bits):
            raise ValueError(f"压缩包包含符号链接，已拒绝解包：{info.filename!r}")
        if info.is_dir():
            rel = _safe_zip_member(info.filename)
            target_dir = (dest_resolved / Path(*rel.parts)).resolve()
            if not target_dir.is_relative_to(dest_resolved):
                raise ValueError(f"压缩包目录越界：{info.filename!r}")
            target_dir.mkdir(parents=True, exist_ok=True)
            continue
        rel = _safe_zip_member(info.filename)
        target_file = (dest_resolved / Path(*rel.parts)).resolve()
        if not target_file.is_relative_to(dest_resolved):
            raise ValueError(f"压缩包文件路径越界：{info.filename!r}")
        target_file.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info, "r") as reader, target_file.open("wb") as writer:
            while block := reader.read(CHUNK_SIZE):
                writer.write(block)


def unpack_bundle(
    bundle_path: Path,
    *,
    dest_root: Path | None = None,
    name: str | None = None,
    relink_root: Path | None = None,
) -> dict:
    """Unpack a MotionForge bundle zip into a task directory and remap sourceKeys."""
    bundle_file = bundle_path.resolve(strict=True)
    root = (dest_root if dest_root is not None else Path(__file__).resolve().parents[2] / "tasks").resolve()
    root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(bundle_file, "r") as archive:
        if "bundle-manifest.json" not in archive.namelist():
            raise ValueError("压缩包缺少 bundle-manifest.json，不是有效的 MotionForge 工程包。")
        manifest = json.loads(archive.read("bundle-manifest.json").decode("utf-8"))
        if manifest.get("format") != BUNDLE_FORMAT:
            raise ValueError(f"不支持的工程包格式：{manifest.get('format')!r}")

        if name is not None:
            task_id = _safe_task_name(name)
            task_dir = root / task_id
            if task_dir.exists():
                raise FileExistsError(f"目标任务目录已存在：{task_dir}")
        else:
            base_id = _safe_task_name(str(manifest.get("taskId") or bundle_file.stem))
            task_id = base_id
            suffix = 1
            while (root / task_id).exists():
                task_id = f"{base_id}-{suffix}"
                suffix += 1
            task_dir = root / task_id

        with tempfile.TemporaryDirectory(dir=root, prefix=".mf-unpack-") as staging:
            staging_dir = Path(staging) / "task"
            staging_dir.mkdir(parents=True, exist_ok=True)
            _extract_bundle_safely(archive, staging_dir)
            # Keep manifest inside 02-work/ for future relink operations
            atomic_json(staging_dir / "02-work" / "bundle-manifest.json", manifest)
            if task_dir.exists():
                raise FileExistsError(f"解包期间目标目录已存在：{task_dir}")
            os.replace(staging_dir, task_dir)

    relink_result = None
    missing_originals: list[dict] = []
    originals = manifest.get("originals", [])

    if manifest.get("mode") == "full" and originals:
        originals_dir = (task_dir / "originals").resolve()
        if originals_dir.is_dir():
            key_mapping: dict[str, str] = {}
            for entry in originals:
                bundled = entry.get("bundledPath")
                old_key = entry.get("sourceKey")
                if bundled:
                    rel = _safe_zip_member(bundled)
                    orig_file = (task_dir / Path(*rel.parts)).resolve()
                    if orig_file.is_file():
                        new_key = source_key_for(orig_file)
                        if old_key:
                            key_mapping[old_key] = new_key
                        entry["sourceKey"] = new_key
                        continue
                missing_originals.append({
                    "sourceKey": old_key,
                    "name": entry.get("name"),
                    "relative": entry.get("relative"),
                })
            atomic_json(task_dir / "02-work" / "source-library.json", {"root": str(originals_dir)})
            _rewrite_source_keys(task_dir, key_mapping)
            atomic_json(task_dir / "02-work" / "bundle-manifest.json", manifest)
    elif originals and relink_root is None:
        missing_originals = [
            {"sourceKey": e.get("sourceKey"), "name": e.get("name"), "relative": e.get("relative")}
            for e in originals
        ]

    if relink_root is not None:
        relink_result = relink_project(task_dir, relink_root)
        missing_originals = relink_result["missing"]

    # Validate unpacked specs and check font warnings
    validated_specs: list[str] = []
    font_warnings: list[dict] = []
    project_root = task_dir / "project"
    spec_files: list[Path] = []
    if (project_root / "spec.json").is_file():
        spec_files.append(project_root / "spec.json")
    spec_files.extend(sorted(project_root.glob("spec.v-*.json")))

    for spec_file in spec_files:
        doc = read_spec(spec_file)
        project = Project.model_validate(doc)
        validated_specs.append(spec_file.name)
        warnings = FontRegistry(project, project_root).warnings()
        for w in warnings:
            font_warnings.append({"spec": spec_file.name, **w})

    return {
        "taskDir": str(task_dir),
        "taskId": task_id,
        "mode": manifest.get("mode"),
        "specs": validated_specs,
        "relink": relink_result,
        "fontWarnings": font_warnings,
        "missingOriginals": missing_originals,
    }
