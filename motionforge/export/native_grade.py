"""Source-linked Jianying color materials. Keep every adjustment segment-local."""
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

import numpy as np

from motionforge.core import cut_color
from motionforge.schema.project import ClipGrade
from motionforge.io import atomic_json


SLIDERS = {
    "exposure": ("brightness", 3, "v2"), "contrast": ("contrast", 100, "v3"),
    "saturation": ("saturation", 100, "v1"), "temperature": ("temperature", 100, "v3"),
    "tint": ("tone", 100, "v3"), "highlights": ("highlight", 100, "v3"),
    "shadows": ("shadow", 100, "v3"),
}


def check_editable(project):
    if any(f.kind == "neural" and f.enabled for f in project.adjustments):
        raise ValueError("请关闭 DLSS，或明确选择仅本次交接未增强原片")


def editing_copy(project, originals_only):
    """A one-off, explicitly requested handoff never changes live effect switches."""
    active = [f for f in project.adjustments if f.kind == "neural" and f.enabled]
    if not originals_only or not active:
        check_editable(project)
        return project, None
    adjustments = [f.model_copy(update={"enabled": False}) if f.kind == "neural" else f
                   for f in project.adjustments]
    copy = project.model_copy(update={"adjustments": adjustments})
    check_editable(copy)
    notes = dict(note="本次交接仅使用未增强原片。以下是原工程中的 DLSS 设置，不会在剪辑软件中自动套用。",
                 fps=project.meta.fps,
                 adjustments=[f.model_dump(exclude_none=True) for f in active],
                 clips=[dict(layer=l.id, finishMix=l.finishMix.model_dump())
                        for l in project.compositions["main"].layers if l.finishMix is not None])
    return copy, notes


def bundle_path():
    from motionforge.studio.local_apps import permission
    if not permission("jianying"):
        return ""
    for base in (Path(os.getenv("ProgramFiles", "C:/Program Files"))/"JianyingPro",
                 Path(os.getenv("LOCALAPPDATA", "."))/"JianyingPro"/"Apps"):
        found = list(base.glob("*/Resources/DefaultAdjustBundle"))
        if found:
            return max(found, key=lambda p: p.stat().st_mtime_ns).as_posix()
    return ""


def bind_local_luts(data):
    """Only for local installs. Portable drafts must keep their own LUT files."""
    from motionforge.studio.local_apps import permission
    if not permission("jianying"):
        return 0
    effects = [e for e in data.get("materials", {}).get("effects", []) if e.get("type") == "lut"]
    if not effects or not os.getenv("LOCALAPPDATA"):
        return 0
    library = Path(os.environ["LOCALAPPDATA"]) / "JianyingPro/User Data/Resources/Lut"
    try:
        entries = json.loads((library / "LutImportCfg.json").read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        return 0
    if not isinstance(entries, list):
        return 0

    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").digest()

    wanted = {}
    for effect in effects:
        if not isinstance(effect.get("path"), str):
            continue
        src = Path(effect["path"].partition(";")[0])
        if src.is_absolute() and src.suffix.lower() == ".cube":
            wanted.setdefault(src, []).append(effect)
    by_hash = {}
    for path, group in wanted.items():
        try:
            by_hash.setdefault(digest(path), []).extend(group)
        except (OSError, ValueError):
            continue
    if not by_hash:
        return 0
    matched = 0
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        path = Path(entry["path"])
        if path.suffix.lower() != ".cube" or not path.is_absolute() or ";" in str(path):
            continue
        try:
            if not path.resolve().is_relative_to(library.resolve()):
                continue
            group = by_hash.pop(digest(path), [])
        except (OSError, ValueError):
            continue
        for effect in group:
            _, sep, bundle = effect["path"].partition(";")
            effect.update(name=entry.get("title") or path.name, path=path.as_posix()+sep+bundle)
            matched += 1
        if not by_hash:
            break
    return matched


def register_sources(meta, data, segments):
    ids = {s["material_id"] for s in segments}
    group = next(g for g in meta["draft_materials"] if g["type"] == 0)
    now = int(time.time())
    for item in data["materials"]["videos"]:
        if item["id"] not in ids:
            continue
        path = Path(item["path"])
        group["value"].append(dict(id=item["local_material_id"], type=0, file_Path=path.as_posix(),
            extra_info=path.name, duration=item["duration"], height=item["height"], width=item["width"],
            import_time=now, create_time=now, import_time_ms=now*1000, metetype="video", md5="",
            roughcut_time_range={"start":0, "duration":item["duration"]},
            sub_time_range={"start":-1, "duration":-1}))


def attach_grades(data, shots, project, root, package, *, segments=None, in_main=None, portable=False):
    bundle = "" if portable else bundle_path()
    effects = data["materials"].setdefault("effects", [])
    sources = {m["id"]:m for m in data["materials"]["videos"]}
    manifest = []
    combined = {}
    if segments is None:
        segments = data["tracks"][0]["segments"][:len(shots)]
    if in_main is None:
        in_main = [True] * len(shots)
    for layer, seg, main in zip(shots, segments, in_main, strict=True):
        material = sources[seg["material_id"]]
        if not material.get("local_material_id"):
            material["local_material_id"] = str(uuid.uuid4()).upper()
        if not main:
            # Studio applies cut adjustments only to direct children of main.
            manifest.append(dict(id=layer.id, source=Path(material["path"]).name,
                                 sourceIn=layer.mediaStart, speed=layer.playbackRate, grade=None, lut=None))
            continue
        asset = project.assets[layer.assetId]
        grade = layer.grade or ClipGrade()
        lut = (grade.inputLut or asset.inputLut) if grade.enabled else None
        cube = cut_color.cube_path(root, lut) if lut else None
        if cube:
            cut_color.read_cube(*cube)
        amount = grade.inputAmount
        look = None
        for f in project.adjustments:
            if f.kind != "lut" or not f.enabled or not f.amount:
                continue
            end = layer.out or project.meta.duration
            if f.start < end and f.end > layer.start:
                if f.start > layer.start or f.end < end:
                    raise ValueError(f"{layer.id} 请先在全局 LUT 边界分割片段")
                look = f
        file = cube[0] if cube else None
        curves = cut_color.curve_key(grade) if grade.enabled else ()
        if look or curves:
            # One LUT slot per segment. Keep the seven basic controls editable.
            key = (cube if grade.enabled else None, amount, curves,
                   (look.lut, look.amount) if look else None)
            if key not in combined:
                size = cut_color.SIZE
                rgb = np.indices((size,)*3,dtype=np.float32)[::-1].reshape(3,-1).T/(size-1)
                if key[0]:
                    rgb = rgb*(1-amount)+cut_color.lookup(cut_color.read_cube(*cube),rgb)*amount
                cut_color.apply_curves(rgb, curves)
                if look:
                    style = cut_color.read_cube(*cut_color.cube_path(root,look.lut))
                    rgb = rgb*(1-look.amount)+cut_color.lookup(style,rgb)*look.amount
                dest = package/f"look-{len(combined)}.cube"
                np.savetxt(dest, rgb, fmt="%.8f", header=f"LUT_3D_SIZE {size}", comments="", encoding="utf-8")
                combined[key] = dest
            file, amount = combined[key], 1
        seg["enable_lut"] = bool(file and (grade.enabled or look))
        seg["enable_adjust"] = grade.enabled
        def add(kind, value, version="", name="", path=bundle):
            ref = str(uuid.uuid4()).upper()
            seg["extra_material_refs"].append(ref)
            effects.append(dict(id=ref, type=kind, name=name, path=path, value=value, version=version,
                                effect_id="7501974767453474064", resource_id="7501974767453474064",
                                source_platform=1, platform="all", apply_target_type=0,
                                adjust_params=[], face_adjust_params=[], sub_type="none"))
        if file:
            add("lut",amount,name=file.name,path=file.as_posix()+";"+bundle)
        if layer.grade:
            for field,(kind,scale,version) in SLIDERS.items():
                add(kind,getattr(grade,field)/scale,version)
        manifest.append(dict(id=layer.id, source=Path(material["path"]).name,
                             sourceIn=layer.mediaStart, speed=layer.playbackRate,
                             grade=grade.model_dump(),lut=file.name if file else None))
    atomic_json(package/"clip-grades.json",manifest)
