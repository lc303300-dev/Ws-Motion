"""Optional standard-library helpers for user-owned scripts inside Blender."""
from bisect import bisect_right
from hashlib import blake2b
import math
import random


def masonry(width, height, block, joint, *, seed=0, stagger=.5):
    """Yield (local center XYZ, dimensions XYZ, tint) in an XZ rectangle."""
    w, d, h = block
    if not all(math.isfinite(v) and v > 0 for v in (width, height, w, d, h)):
        raise ValueError("尺寸需为正有限数")
    if not 0 <= joint < min(w, h) or not 0 <= stagger < 1:
        raise ValueError("请检查缝宽和错缝比例")
    for row in range(math.ceil(height/h)):
        z = row*h
        dz = min(h, height-z)-joint
        if dz <= 0:
            continue
        offset = stagger*w if row%2 else 0
        for col in range(math.ceil((width+offset)/w)):
            x = col*w-offset
            left, right = max(0, x), min(width, x+w)
            if right-left <= joint:
                continue
            key = blake2b(f"{seed}/{row}/{col}".encode(), digest_size=8).digest()
            tint = random.Random(key).uniform(.84, 1.12)
            yield ((left+right)/2, 0, z+(dz+joint)/2), (right-left-joint, d, dz), tint


def linked_blocks(collection, prototype, layout, *, color=(.5, .45, .4)):
    """Share a centered unit mesh. Use Object Info Color in its material."""
    import bpy
    if prototype.type != "MESH":
        raise ValueError("原型必须是网格")
    for center, dimensions, tint in layout:
        obj = bpy.data.objects.new(prototype.name, prototype.data)
        obj.location = center
        obj.scale = dimensions
        obj.color = (*[min(1., max(0., c*tint)) for c in color], 1.)
        collection.objects.link(obj)
        yield obj


def weathered_material(name, *, scale=4., bump=.003, wetness=.25):
    """New editable material. Noise in object space drives roughness and relief."""
    import bpy
    if not (0 < scale < math.inf and 0 <= bump < math.inf and 0 <= wetness <= 1):
        raise ValueError("请检查噪声尺度、凹凸距离及湿度")
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    graph = mat.node_tree
    graph.nodes.clear()

    def node(kind, x, y):
        result = graph.nodes.new("ShaderNode"+kind)
        result.location = x, y
        return result

    output = node("OutputMaterial", 700, 100)
    surface = node("BsdfPrincipled", 360, 100)
    info = node("ObjectInfo", 0, 380)
    texture = node("TexCoord", -700, 0)
    noise = node("TexNoise", -430, 0)
    noise.noise_dimensions = "4D"
    noise.inputs["Scale"].default_value = scale
    noise.inputs["Detail"].default_value = 5
    rough = node("MapRange", -100, 40)
    rough.inputs["To Min"].default_value = .48-.42*wetness
    rough.inputs["To Max"].default_value = .9-.55*wetness
    relief = node("Bump", -100, -300)
    relief.inputs["Distance"].default_value = bump
    link = graph.links.new
    link(texture.outputs["Object"], noise.inputs["Vector"])
    link(info.outputs["Random"], noise.inputs["W"])
    link(noise.outputs["Fac"], rough.inputs["Value"])
    link(noise.outputs["Fac"], relief.inputs["Height"])
    link(info.outputs["Color"], surface.inputs["Base Color"])
    link(rough.outputs["Result"], surface.inputs["Roughness"])
    link(relief.outputs["Normal"], surface.inputs["Normal"])
    link(surface.outputs["BSDF"], output.inputs["Surface"])
    return mat


def tile_levels(bounds, positions, thresholds):
    """Pick finest required LOD across all sampled camera positions, omit distant tiles."""
    limits = tuple(thresholds)
    cameras = tuple(positions)
    if not cameras or not limits or not all(0 < t < math.inf for t in limits) or any(
            a >= b for a, b in zip(limits, limits[1:])):
        raise ValueError("需要相机位置和递增的正距离阈值")
    def valid(point):
        return len(point) == 3 and all(math.isfinite(x) for x in point)
    if not all(valid(p) for p in cameras):
        raise ValueError("相机位置无效")
    levels = {}
    for key, (low, high) in bounds.items():
        if not valid(low) or not valid(high) or any(a > b for a, b in zip(low, high)):
            raise ValueError("分块边界无效")
        nearest = min(math.hypot(*(max(a-x, 0, x-b) for a, b, x in zip(low, high, p)))
                      for p in cameras)
        level = bisect_right(limits, nearest)
        if level < len(limits):
            levels[key] = level
    return levels


def sync_tiles(active, desired, load, unload):
    """active maps keys to (level, handle). Callbacks own their Blender data."""
    for key, (level, handle) in list(active.items()):
        if desired.get(key) != level:
            unload(handle)
            del active[key]
    for key, level in desired.items():
        if key not in active:
            active[key] = level, load(key, level)


def resume_frames(numbers, directory, revision, render, *, suffix=".png", validate=None):
    """Publish a frame only after render(frame, path) and optional validate(path) succeed.

    One writer per directory. Revision identifies all scene, script and dependency inputs.
    """
    import hashlib
    import json
    from pathlib import Path
    import re
    import tempfile

    if not isinstance(revision, str) or not revision.strip() or not re.fullmatch(r"\.[a-zA-Z0-9]+", suffix):
        raise ValueError("请指定版本和文件扩展名")
    root = Path(directory).resolve()
    root.mkdir(exist_ok=True, parents=True)
    manifest = root/"checkpoint.json"
    if manifest.is_symlink():
        raise ValueError("检查点文件不能是链接")
    plan = dict(revision=revision, suffix=suffix, hashes={})
    if manifest.exists():
        saved = json.loads(manifest.read_text(encoding="utf-8"))
        if saved.get("revision") != revision or saved.get("suffix") != suffix:
            raise ValueError("渲染版本或格式已改变，请使用新目录")
        plan = saved
    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    done, skipped = [], []
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for frame in numbers:
            if not isinstance(frame, int):
                raise ValueError("帧号需要整数")
            name = f"{frame:06d}{suffix}"
            dest = root/name
            if dest.is_symlink() or (dest.exists() and name not in plan["hashes"]):
                raise ValueError(f"拒绝覆盖未知文件 {dest}")
            if dest.is_file() and digest(dest) == plan["hashes"][name]:
                skipped.append(frame)
                continue
            stage = Path(tmp)/name
            render(frame, stage)
            if stage.is_symlink() or not stage.is_file() or not stage.stat().st_size:
                raise ValueError(f"帧 {frame} 输出无效")
            if validate and not validate(stage):
                raise ValueError(f"帧 {frame} 验证失败")
            plan["hashes"][name] = digest(stage)
            state = Path(tmp)/manifest.name
            state.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            state.replace(manifest)
            stage.replace(dest)
            done.append(frame)
    return dict(rendered=done, skipped=skipped)
