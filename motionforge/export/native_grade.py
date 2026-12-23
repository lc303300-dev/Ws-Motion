"""Source-linked Jianying color materials. Keep every adjustment segment-local."""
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
        raise ValueError("请先在时间线上关闭神经增强，再导出剪映或 Pr 工程")
    for layer in project.compositions["main"].layers:
        if not layer.enabled or layer.type != "video":
            continue
        if layer.loop or layer.timeRemap or layer.reverseTrim or layer.playbackRate <= 0:
            raise ValueError(f"{layer.id} 可编辑工程只支持正向恒定变速")


def bundle_path():
    for base in (Path(os.getenv("ProgramFiles", "C:/Program Files"))/"JianyingPro",
                 Path(os.getenv("LOCALAPPDATA", "."))/"JianyingPro"/"Apps"):
        found = list(base.glob("*/Resources/DefaultAdjustBundle"))
        if found:
            return max(found, key=lambda p: p.stat().st_mtime_ns).as_posix()
    return ""


def register_sources(meta, data, count):
    ids = {s["material_id"] for s in data["tracks"][0]["segments"][:count]}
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


def attach_grades(data, shots, project, root, package):
    bundle = bundle_path()
    effects = data["materials"].setdefault("effects", [])
    sources = {m["id"]:m for m in data["materials"]["videos"]}
    manifest = []
    combined = {}
    for layer, seg in zip(shots, data["tracks"][0]["segments"]):
        material = sources[seg["material_id"]]
        if not material.get("local_material_id"):
            material["local_material_id"] = str(uuid.uuid4()).upper()
        asset = project.assets[layer.assetId]
        grade = layer.grade or ClipGrade()
        lut = grade.inputLut or asset.inputLut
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
        if look:
            # Jianying has a single LUT slot. Compose the two LUTs, but leave
            # the seven basic controls independently editable.
            key = (cube if grade.enabled else None, amount, look.lut, look.amount)
            if key not in combined:
                size = cut_color.SIZE
                rgb = np.indices((size,)*3,dtype=np.float32)[::-1].reshape(3,-1).T/(size-1)
                if key[0]:
                    rgb = rgb*(1-amount)+cut_color.lookup(cut_color.read_cube(*cube),rgb)*amount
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
