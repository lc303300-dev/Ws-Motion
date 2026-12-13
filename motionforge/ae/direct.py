"""Write editable AEP packages using the shared MotionForge compiler."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from py_aep import AlphaMode, BlendingMode, FootageItem, ImportOptions, KeyframeEase, KeyframeInterpolationType as Interpolation, new, parse

from motionforge.ae.spec2ae import Compiler, _layer_local_content_is_static, basis
from motionforge.io import project_delivery_directory


class DirectCompiler(Compiler):
    def __init__(self, project, root, output):
        super().__init__(project, root, output)
        self.baked = []
        self.bake_run = uuid4().hex

    def bake(self, layer, comp):
        self.baked.append(layer.name or layer.id)
        return super().bake(layer, comp, cache_key=self.bake_run + str(len(self.baked)))

    def bake_static(self, layer, comp, comp_cid, *, parent_override=None, transform_override=None):
        self.baked.append(layer.name or layer.id)
        return super().bake_static_sprite(
            layer, comp, comp_cid,
            cache_key=self.bake_run + str(len(self.baked)),
            parent_override=parent_override,
            transform_override=transform_override,
        )

    def layer(self, layer, comp, comp_cid, nodes):
        native_nodes = []
        entry = super().layer(layer, comp, comp_cid, native_nodes)
        records = [*native_nodes, entry] if entry else native_nodes
        unsupported = any(record.get(key) for record in records
                          for key in ("masks", "motionEffects", "soft", "fds", "blur", "shearPart"))
        unsupported |= any(track.get("loop") or any(len(key) > 2 and isinstance(key[2], dict) and key[2].get("fx")
                           for key in track.get("k", ()))
                           for record in records for name in ("px", "py", "scale", "rot", "op")
                           if (track := record.get(name)))
        if entry and (unsupported or entry["t"] in {"text", "vsvg"}
                      or entry.get("timeRemap") or entry.get("loop") or entry.get("rate", 1) <= 0):
            if any(child.parent == layer.id for child in comp.layers):
                raise ValueError(f"「{layer.name or layer.id}」有子图层且使用了直写暂不支持的属性，请使用旧版导出引擎。")
            if (_layer_local_content_is_static(layer) and layer.transform.skew == 0
                    and not any(track.get("loop") or any(len(key) > 2 and isinstance(key[2], dict) and key[2].get("fx")
                                for key in track.get("k", ()))
                                for name in ("px", "py", "scale", "rot", "op")
                                if (track := entry.get(name)))):
                kept_nodes = [node for node in native_nodes if node["k"] != layer.id + "::text-origin"]
                if layer.baseMatrix is not None:
                    nodes.extend(kept_nodes)
                    tail_xf = basis(layer.baseMatrix)[1].model_copy(update={"opacity": layer.transform.opacity})
                    return self.bake_static(layer, comp, comp_cid,
                                            parent_override=layer.id + "::basis",
                                            transform_override=tail_xf)
                return self.bake_static(layer, comp, comp_cid)
            return self.bake(layer, comp)
        if unsupported:
            raise ValueError(f"「{layer.name or layer.id}」的空对象动画需要旧版导出引擎。")
        nodes.extend(native_nodes)
        return entry


def apply_track(prop, track, fps, factors):
    def convert(values):
        mapped = [value * factor for value, factor in zip(values, factors, strict=True)]
        if len(factors) == 1:
            return mapped[0]
        return mapped + list(initial)[len(mapped):]

    initial = prop.value
    if "v" in track:
        prop.value = convert(track["v"])
        return
    for frame, values, *_ in track["k"]:
        prop.set_value_at_time(frame / fps, convert(values))
    for start, end in zip(track["k"], track["k"][1:]):
        if len(start) < 3:
            continue
        start_frame, first, curve = start
        end_frame, last = end[:2]
        left, right = prop.nearest_key(start_frame / fps), prop.nearest_key(end_frame / fps)
        if isinstance(curve, dict):
            if curve.get("hold"):
                left.out_interpolation_type = Interpolation.HOLD
            continue
        outgoing, incoming = [], []
        easing = [*curve, *([curve[-1]] * (len(left.out_temporal_ease) - len(curve)))]
        for x1, y1, x2, y2 in easing:
            x1, x2 = max(.001, x1), min(.999, x2)
            index = len(outgoing)
            delta = (last[index] - first[index]) * factors[index] if index < len(factors) else 0
            slope = delta * fps / (end_frame - start_frame)
            outgoing.append(KeyframeEase(slope * y1 / x1, x1 * 100))
            incoming.append(KeyframeEase(slope * (1 - y2) / (1 - x2), (1 - x2) * 100))
        left.out_interpolation_type = right.in_interpolation_type = Interpolation.BEZIER
        left.out_temporal_ease, right.in_temporal_ease = outgoing, incoming


def apply_transform(layer, entry, fps, multiplier=(1, 1), offset=(0, 0)):
    transform = layer.transform
    anchor = [(position + shift) / scale for position, shift, scale in zip(entry["org"], offset, multiplier)]
    apply_track(transform.anchor_point, {"v": anchor}, fps, (1, 1))
    px, py = entry["px"], entry["py"]
    if "v" in px and "v" in py:
        apply_track(transform.position, {"v": [px["v"][0], py["v"][0]]}, fps, (1, 1))
    else:
        transform.position.dimensions_separated = True
        apply_track(transform.position.get_separation_follower(0), px, fps, (1,))
        apply_track(transform.position.get_separation_follower(1), py, fps, (1,))
    apply_track(transform.scale, entry["scale"], fps, multiplier)
    apply_track(transform.rotation, entry["rot"], fps, (1,))
    apply_track(transform.opacity, entry["op"], fps, (1,))


def write_aep(manifest, compiled, output, progress, before_publish=None):
    project = new(version="25.6x101", platform="windows").project
    fps = manifest["fps"]
    root = project.root_folder
    folders = {key: root.add_folder(name) for key, name in
               (("master", "01_Master"), ("scenes", "02_Scenes"), ("components", "03_Components"))}
    media_folder = root.add_folder("04_Assets")
    comps, media = {}, {}
    documents = {entry["cid"]: json.loads((compiled / entry["file"]).read_text(encoding="utf-8"))
                 for entry in manifest["comps"]}
    total = (len(documents) * 2 + len(manifest["audio"]) + 1
             + sum(len(doc["layers"]) + len(doc.get("nodes", ())) for doc in documents.values()))
    done = 0

    def advance():
        nonlocal done
        done += 1
        progress("writing-aep", done, total)

    def footage(path, name, sequence=False, video=False):
        if path not in media:
            options = ImportOptions(output / path)
            options.sequence = sequence
            source = project.import_file(options)
            source.name, source.parent_folder = name, media_folder
            if video and source.main_source.has_alpha:
                source.main_source.alpha_mode = AlphaMode.STRAIGHT
            if sequence:
                source.main_source.conform_frame_rate = fps
            media[path] = source
        return media[path]

    for entry in manifest["comps"]:
        label = manifest["project"] if entry["cid"] == manifest["root"] else entry["label"]
        parent = folders[entry["folder"]]
        comps[entry["cid"]] = parent.add_comp(label, entry["w"], entry["h"], 1, entry["frames"] / fps, fps)
        advance()
    for meta in manifest["comps"]:
        comp = comps[meta["cid"]]
        if meta["bg"].startswith("rgb("):
            color = [int(value) / 255 for value in meta["bg"][4:-1].split(",")]
            comp.add_solid(color, "Background", comp.width, comp.height, 1, comp.duration).locked = True
        contents = documents[meta["cid"]]
        layers = {}
        nodes = contents.get("nodes", [])
        for entry in contents["layers"]:
            kind = entry["t"]
            multiplier, offset = (1, 1), (0, 0)
            if kind == "comp":
                layer = comp.add(comps[entry["cid"]])
                layer.collapse_transformation = entry["collapse"]
                rate = entry.get("rate", 1)
                if rate != 1:
                    layer.stretch = 100.0 / rate
                layer.start_time = entry["startF"] / fps - entry.get("mediaStart", 0) / rate
            elif kind in {"image", "video"}:
                layer = comp.add(footage(entry["src"], entry["assetName"], video=kind == "video"))
                sx, sy = entry["w"] / entry["nw"], entry["h"] / entry["nh"]
                multiplier = (sx, sy)
                if entry["fit"] == "contain":
                    multiplier = (min(sx, sy),) * 2
                    offset = ((entry["nw"] * multiplier[0] - entry["w"]) / 2,
                              (entry["nh"] * multiplier[1] - entry["h"]) / 2)
                elif entry["fit"] == "cover":
                    multiplier = (max(sx, sy),) * 2
                    offset = ((entry["nw"] * multiplier[0] - entry["w"]) / 2,
                              (entry["nh"] * multiplier[1] - entry["h"]) / 2)
                if kind == "video":
                    rate = entry.get("rate", 1)
                    if rate != 1:
                        layer.stretch = 100.0 / rate
                    layer.start_time = entry["inF"] / fps - entry["mediaStart"] / rate
                    layer.audio_enabled = False
            elif kind == "box":
                width, height = entry["size"]["v"]
                layer = comp.add_solid(entry["bg"]["v"][:3], entry["label"], round(width), round(height), 1, comp.duration)
                alpha = entry["bg"]["v"][3]
                op = entry["op"]
                entry = {**entry, "op": {"v": [op["v"][0] * alpha]} if "v" in op else {
                    **op, "k": [[frame, [value[0] * alpha], *ease] for frame, value, *ease in op["k"]]}}
            elif kind == "seq":
                layer = comp.add(footage(entry["dir"] + "/f_00000.png", entry["label"], entry["pngs"] > 1))
                if entry["pngs"] > 1 and entry.get("startF"):
                    layer.start_time = entry["startF"] / fps
            else:
                raise ValueError(f"「{entry['label']}」需要旧版导出引擎。")
            layer.in_point = round(entry["inF"], 6) / fps
            layer.out_point = round(entry["outF"], 6) / fps
            layer.enabled = entry.get("enabled", True)
            if entry.get("blend", "normal") != "normal":
                mode = entry["blend"].upper().replace("-", "_")
                layer.blending_mode = BlendingMode["SILHOUETE_ALPHA" if mode == "SILHOUETTE_ALPHA" else mode]
            layer.name, layer.label = entry["label"], entry["labelColor"]
            layers[entry["k"]] = layer
            apply_transform(layer, entry, fps, multiplier, offset)
            advance()
        for entry in nodes:
            layer = comp.add_null(comp.duration)
            layer.name, layer.shy = entry["label"], entry.get("shy", False)
            layer.label = entry["labelColor"]
            layers[entry["k"]] = layer
            apply_transform(layer, entry, fps)
            advance()
        for entry in contents["layers"] + nodes:
            if entry.get("parent"):
                layers[entry["k"]].set_parent_with_jump(layers[entry["parent"]])
        comp.hide_shy_layers = True
        advance()
    comp = comps[manifest["root"]]
    for entry in manifest["audio"]:
        layer = comp.add(footage(entry["file"], entry["assetName"]))
        layer.name, layer.label = entry["label"], entry["labelColor"]
        layer.start_time = entry["start"] - entry["mediaStart"]
        layer.in_point = entry["start"]
        layer.out_point = min(comp.duration, entry["start"] + entry["dur"])
        layer.audio_enabled = entry["enabled"]
        levels = layer.property("ADBE Audio Group").property("ADBE Audio Levels")
        levels.value = [entry["gainDb"]] * 2
        if entry["fadeIn"] or entry["fadeOut"]:
            levels.expression = (
                f"var f={entry['fadeIn']}, g={entry['fadeOut']};\n"
                "var a=Math.min(1,f?(time-inPoint)/f:1,g?(outPoint-time)/g:1);\n"
                "var d=20*Math.log(Math.max(1e-5,a))/Math.LN10; [value[0]+d,value[1]+d];"
            )
        layer.move_to_end()
        advance()
    path = output / "project.aep"
    temporary = output / f".python-{uuid4().hex}.aep"
    try:
        project.save(temporary)
        advance()
        progress("checking-aep")
        readback = parse(temporary).project
        if sorted((comp.name, len(comp.layers)) for comp in readback.compositions) != sorted(
            (comp.name, len(comp.layers)) for comp in comps.values()
        ):
            raise RuntimeError("AEP 合成回读校验失败。")
        referenced = [Path(item.file) for item in readback.items.values() if isinstance(item, FootageItem) and item.file]
        if len(referenced) != len(media) or any(not file.is_file() for file in referenced):
            raise RuntimeError("AEP 素材回读校验失败。")
        if before_publish:
            before_publish()
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path, len(comps), len(media)


def export_direct(project, root: Path, *, progress, before_publish=None):
    output = project_delivery_directory(root) / "after-effects" / "direct"
    cache = root / ".cache"
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="aep-", dir=cache) as temporary:
        compiled = Path(temporary)
        progress("packaging")
        compiler = DirectCompiler(project, root, compiled)
        manifest = compiler.compile(progress=lambda done, total: progress("packaging", done, total))
        assets = output / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        sources = list((compiled / "assets").iterdir())
        for index, source in enumerate(sources, start=1):
            target = assets / source.name
            if not target.exists():
                os.replace(source, target)
            progress("packaging", index, len(sources))
        progress("writing-aep")
        path, comp_count, media_count = write_aep(manifest, compiled, output, progress, before_publish)
    return {"aep": str(path), "engine": "direct", "compositions": comp_count, "media": media_count,
            "bakedLayers": compiler.baked}
