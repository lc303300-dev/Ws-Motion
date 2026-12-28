"""Write editable AEP packages using the shared MotionForge compiler."""

import json
import math
from contextlib import nullcontext, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from py_aep import AlphaMode, BlendingMode, FootageItem, ImportOptions, KeyframeInterpolationType as Interpolation, new, parse

from motionforge.ae import color_curves, color_mixer, editable_tracks, native
from motionforge.ae.handoff import collect_color, needs_sidecar
from motionforge.ae.native import apply_track
from motionforge.ae.package import stage_assets
from motionforge.ae.spec2ae import Compiler, _layer_local_content_is_static, basis
from motionforge.ae.timing import layer_span, source_timing
from motionforge.core.animation import needs_sampling, source_time
from motionforge.core.camera_sync import Capture
from motionforge.core.timebase import frame_count
from motionforge.io import atomic_json, project_delivery_directory, publish_with_reports


class DirectCompiler(Compiler):
    def __init__(self, project, root, output, *, editable=True):
        super().__init__(project, root, output, editable=editable)
        self.baked = []
        self.color_layers = set()
        self.bake_run = uuid4().hex
        self.synced_comps = {
            cid for cid, comp in self.project.compositions.items()
            if any(layer.type == "video" and self.project.assets[layer.assetId].cameraSync
                   for layer in comp.layers)
        }
        # Baking a containing precomp would disconnect its editable camera
        # from the master even if the source shot still existed in the file.
        while parents := {
            cid for cid, comp in self.project.compositions.items()
            if cid not in self.synced_comps and any(layer.compId in self.synced_comps for layer in comp.layers)
        }:
            self.synced_comps.update(parents)

    def check_bake(self, layer):
        if layer.compId in self.synced_comps:
            raise ValueError(f"「{layer.name or layer.id}」包含同步摄像机，不能转为烘焙素材，请使用 After Effects 写入。")

    def bake(self, layer, comp):
        self.check_bake(layer)
        self.baked.append(layer.name or layer.id)
        return super().bake(layer, comp, cache_key=self.bake_run + str(len(self.baked)))

    def bake_static(self, layer, comp, comp_cid, *, parent_override=None, transform_override=None):
        self.check_bake(layer)
        self.baked.append(layer.name or layer.id)
        return super().bake_static_sprite(
            layer, comp, comp_cid,
            cache_key=self.bake_run + str(len(self.baked)),
            parent_override=parent_override,
            transform_override=transform_override,
        )

    def layer(self, layer, comp, comp_cid, nodes):
        native_nodes = []
        animated = self.editable and needs_sampling(layer) and layer.id not in self._bake_ids[comp_cid]
        basic = editable_tracks.initial(layer) if animated else layer
        entry = super().layer(basic, comp, comp_cid, native_nodes)
        records = [*native_nodes, entry] if entry else native_nodes
        if self.editable:
            if (entry and comp_cid == "main" and entry["t"] in {"image", "video"}
                    and layer.id not in self._bake_ids[comp_cid] and not entry.get("cameraSync")
                    and layer.finishMix is None):
                self.color_layers.add(layer.id)
            if animated and entry:
                editable_tracks.animated_content(entry, layer, self.fps, comp.duration, self.native_text)
            for record in records:
                editable_tracks.set_loop_duration(record, comp.duration)
            if not entry or not entry.get("cameraSync"):
                nodes.extend(native_nodes)
                return entry
        unsupported = any(record.get(key) for record in records
                          for key in ("masks", "motionEffects", "soft", "fds", "blur", "shearPart"))
        unsupported |= any(track.get("loop") or any(len(key) > 2 and isinstance(key[2], dict) and key[2].get("fx")
                           for key in track.get("k", ()))
                           for record in records for name in ("px", "py", "scale", "rot", "op")
                           if (track := record.get(name)))
        if entry and entry.get("cameraSync"):
            if unsupported and not self.editable:
                raise ValueError(f"「{entry['label']}」的遮罩、效果或复杂变换需要 After Effects 写入才能保留摄像机。")
            # Retime the enclosing shot, never the rendered plate alone.
            if (layer.timeRemap or layer.loop or layer.playbackRate != 1 or layer.mediaStart or layer.reverseTrim
                    or entry["vdur"] > entry["sourceDuration"] + 1e-7):
                start = frame_count(layer.start, self.fps)
                stop = frame_count(layer.out or comp.duration, self.fps)
                if start >= stop:
                    raise ValueError(f"「{entry['label']}」没有可采样的合成帧")
                rate = entry["sourceFps"]
                entry["shotTimes"] = [
                    [i/self.fps, math.floor(source_time(layer, i/self.fps, entry["sourceDuration"], rate)
                                            * rate + 1e-7)/rate] for i in range(start, stop)]
            nodes.extend(native_nodes)
            return entry
        if entry and (unsupported or entry["t"] in {"text", "vsvg"}
                      or entry.get("rate", 1) == 0):
            if any(child.parent == layer.id for child in comp.layers):
                raise ValueError(f"「{layer.name or layer.id}」有子图层且使用了直写暂不支持的属性，请使用 After Effects 写入。")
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
            raise ValueError(f"「{layer.name or layer.id}」的空对象动画需要 After Effects 写入。")
        nodes.extend(native_nodes)
        return entry


def apply_transform(layer, entry, fps, multiplier=(1, 1), offset=(0, 0)):
    transform = layer.transform
    anchor = entry["org"]
    if isinstance(anchor, dict):
        anchor = {**anchor, "k": [[t, [v + d for v, d in zip(values, offset)], *curve]
                                 for t, values, *curve in anchor["k"]]}
    else:
        anchor = {"v": [v + d for v, d in zip(anchor, offset)]}
    apply_track(transform.anchor_point, anchor, fps, tuple(1 / s for s in multiplier))
    px, py = entry["px"], entry["py"]
    if "v" in px and "v" in py:
        apply_track(transform.position, {"v": [px["v"][0], py["v"][0]]}, fps, (1, 1))
    else:
        transform.position.dimensions_separated = True
        apply_track(transform.position.get_separation_follower(0), px, fps, (1,))
        apply_track(transform.position.get_separation_follower(1), py, fps, (1,))
    apply_track(transform.scale, entry["scale"], fps, multiplier)
    apply_track(transform.rotation, entry["rot"], fps, (1,))
    apply_track(transform.opacity, entry["op"], fps, (entry.get("doc0", {}).get("alpha", 1),))


def hold_keys(prop, times, values):
    prop.set_values_at_times(times, values)
    for key in prop.keyframes:
        key.out_interpolation_type = Interpolation.HOLD


def camera_properties(camera):
    tr = camera.transform
    return (tr.position, tr.property("ADBE Anchor Point"), tr.property("ADBE Rotate Z"),
            camera.property("ADBE Camera Options Group").property("ADBE Camera Zoom"))


def camera_shot(entry, output, folder, media_folder, source):
    capture = Capture.load(output / entry["cameraSync"], output / entry["src"],
                           entry["nw"], entry["nh"], entry["sourceFps"],
                           round(entry["sourceDuration"] * entry["sourceFps"]))
    w, h, scale = capture.width, capture.height, capture.units
    samples = capture.samples
    times = [s.frame / capture.fps for s in samples]
    shot = folder.add_comp("3D - " + entry["label"], w, h, 1, len(samples)/capture.fps, capture.fps)
    shot.preserve_nested_frame_rate = True
    shot.add(source)
    camera = shot.add_camera("Three Camera", [w/2, h/2])

    def point(x, y, z):
        return [w/2 + scale*x, h/2 - scale*y, -scale*z]

    # Two-node camera looking down the negative local Z axis. The final
    # view basis includes parent motion and roll, unlike the authored Euler keys.
    position, target, roll, zoom = [], [], [], []
    for sample in samples:
        m = sample.data.matrixWorld
        position.append(point(*m[12:15]))
        target.append(point(m[12]-m[8], m[13]-m[9], m[14]-m[10]))
        roll.append(math.degrees(math.atan2(-m[1], m[5])))
        zoom.append(h * sample.data.projectionMatrix[5]/2)
    for prop, values in zip(camera_properties(camera), (position, target, roll, zoom), strict=True):
        hold_keys(prop, times, values)
    for index, anchor in enumerate(samples[0].data.points):
        node = shot.add_null(shot.duration)
        node.source.parent_folder = media_folder
        node.three_d_layer = True
        node.name = "Anchor - " + anchor.id
        hold_keys(node.transform.position, times, [point(*s.data.points[index].world) for s in samples])
    return shot


def verify_shots(shots, readback):
    """Check native layers and their sampled tracks before replacing a previous AEP."""
    by_id = {comp.id: comp for comp in readback.compositions}

    def check_track(original, saved):
        if not saved.keyframes or len(saved.keyframes) != len(original.keyframes):
            raise RuntimeError("AEP 摄像机同步关键帧数量不符")
        for a, b in zip(original.keyframes, saved.keyframes):
            if (abs(a.time - b.time) > 1e-5 or a.value != b.value
                    or b.out_interpolation_type != Interpolation.HOLD):
                raise RuntimeError(f"AEP 摄像机同步关键帧回读不符，时间 {a.time:.6f}s")

    for original in shots:
        saved = by_id.get(original.id)
        if (not saved or len(saved.camera_layers) != 1 or not saved.preserve_nested_frame_rate
                or len(saved.layers) != len(original.layers) or saved.layers[-1].is_3d
                or saved.layers[-1].source.id != original.layers[-1].source.id):
            raise RuntimeError(f"「{original.name}」摄像机或底片回读失败")
        for a, b in zip(camera_properties(original.camera_layers[0]), camera_properties(saved.camera_layers[0])):
            check_track(a, b)
        for a, b in zip(original.layers[:-2], saved.layers[:-2]):
            if not b.null_layer or not b.is_3d or a.name != b.name:
                raise RuntimeError(f"「{original.name}」定位点 {a.name} 回读失败")
            check_track(a.transform.position, b.transform.position)


def _verify_layers(comps, readback):
    """Verify layer identities, sources, ordering and controls after binary serialization."""
    saved = {comp.id: comp for comp in readback.compositions}
    if len(saved) != len(comps):
        raise RuntimeError("AEP 合成数量回读失败。")

    def identity(layer):
        ref = getattr(layer, "source", None)
        return (type(layer).__name__, layer.id, layer.name, getattr(ref, "id", None),
                getattr(layer.parent, "id", None), layer.enabled, layer.audio_enabled,
                layer.time_remap_enabled, layer.effects.num_properties, layer.masks.num_properties)

    def controls(layer):
        tr = layer.transform
        props = [tr.anchor_point, tr.position, tr.scale, tr.rotation, tr.opacity]
        if tr.position.dimensions_separated:
            props.extend(tr.position.get_separation_follower(i) for i in (0, 1))
        if layer.time_remap_enabled:
            props.append(layer.property("ADBE Time Remapping"))
        return [len(p.keyframes) for p in props]

    for comp in comps:
        other = saved.get(comp.id)
        if (not other or (comp.name, comp.width, comp.height, len(comp.layers)) !=
                (other.name, other.width, other.height, len(other.layers))):
            raise RuntimeError(f"AEP 合成「{comp.name}」回读失败。")
        if comp.camera_layers:
            continue  # verify_shots checks the camera, 3D anchor tracks and plate.
        for a, b in zip(comp.layers, other.layers, strict=True):
            if (identity(a) != identity(b) or controls(a) != controls(b)
                    or abs(a.in_point-b.in_point) > .001 or abs(a.out_point-b.out_point) > .001):
                raise RuntimeError(f"AEP 图层「{comp.name} / {a.name}」的素材、层级、时间或属性回读不符。")


def write_aep(manifest, compiled, output, progress, before_publish=None, *, filename="project.aep",
              report, exclusive, curves, mixers):
    project = new(version="25.6x101", platform="windows").project
    fps = manifest["fps"]
    root = project.root_folder
    folders = {key: root.add_folder(name) for key, name in
               (("master", "01_Master"), ("scenes", "02_Scenes"), ("components", "03_Components"))}
    media_folder = root.add_folder("04_Assets")
    fonts = {entry["css"]: entry for entry in manifest["fonts"]}
    comps, media = {}, {}
    shots, text_sources, graded = [], [], {}
    documents = {entry["cid"]: json.loads((compiled / entry["file"]).read_text(encoding="utf-8"))
                 for entry in manifest["comps"]}
    total = (len(documents) * 2 + len(manifest["audio"]) + 1
             + sum(len(doc["layers"]) + len(doc.get("nodes", ())) for doc in documents.values()))
    done = 0

    def advance():
        nonlocal done
        done += 1
        progress("writing-aep", done, total)

    def footage(path, name, sequence=False, video=False, premul=False):
        if path not in media:
            options = ImportOptions(output / path)
            options.sequence = sequence
            source = project.import_file(options)
            source.name, source.parent_folder = name, media_folder
            if video and source.main_source.has_alpha:
                if premul:
                    source.main_source.alpha_mode = AlphaMode.PREMULTIPLIED
                    source.main_source.premul_color = (0, 0, 0)
                else:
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
        layers, mattes = {}, {}
        nodes = contents.get("nodes", [])
        for entry in contents["layers"]:
            kind = entry["t"]
            multiplier, offset = (1, 1), (0, 0)
            if kind == "comp":
                layer = comp.add(comps[entry["cid"]])
                layer.collapse_transformation = entry["collapse"]
                source_timing(layer, entry, fps, comps[entry["cid"]].duration, fps)
            elif kind in {"image", "video"}:
                source = footage(entry["src"], entry["assetName"], video=kind == "video",
                                 premul=bool(entry.get("premulAlpha")))
                if entry.get("cameraSync"):
                    source = camera_shot(entry, output, folders["components"], media_folder, source)
                    shots.append(source)
                layer = comp.add(source)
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
                if entry.get("cameraSync"):
                    layer.start_time = entry["inF"] / fps
                    if mapping := entry.get("shotTimes"):
                        layer.time_remap_enabled = True
                        prop = layer.property("ADBE Time Remapping")
                        prop.remove_all_keys()
                        hold_keys(prop, [t for t, _ in mapping], [v for _, v in mapping])
                    layer.audio_enabled = False
                elif kind == "video":
                    source_timing(layer, entry, fps, entry.get("sourceDuration"), entry.get("sourceFps"))
                    layer.audio_enabled = False
            elif kind == "text" and entry.get("motionEffects"):
                source, offset = native.text_effect_source(folders["components"], entry, fonts, comp.duration, fps)
                text_sources.append(source)
                layer = comp.add(source)
                layer.comment = "双击编辑文字。效果、蒙版和运动保留在当前图层。"
            elif kind == "text":
                layer = native.text_layer(comp, entry, fonts, fps)
            elif kind == "vsvg":
                layer = native.shape_layer(comp, entry, fps)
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
                raise ValueError(f"「{entry['label']}」需要 After Effects 写入。")
            layer_span(layer, entry, fps)
            layer.enabled = entry.get("enabled", True)
            if entry.get("blend", "normal") != "normal":
                mode = entry["blend"].upper().replace("-", "_")
                layer.blending_mode = BlendingMode["SILHOUETE_ALPHA" if mode == "SILHOUETTE_ALPHA" else mode]
            layer.name, layer.label = entry["label"], entry["labelColor"]
            if entry.get("group"):
                layer.comment = (entry["group"] + "  " + (layer.comment or "")).strip()
            layers[entry["k"]] = layer
            apply_transform(layer, entry, fps, multiplier, offset)
            native.masks(layer, entry, multiplier, offset, fps)
            if meta["cid"] == "main" and entry["k"] in curves:
                color_curves.apply(layer, curves[entry["k"]])
                graded[layer.id] = color_curves, curves[entry["k"]]
            elif meta["cid"] == "main" and entry["k"] in mixers:
                color_mixer.apply(layer, mixers[entry["k"]])
                graded[layer.id] = color_mixer, mixers[entry["k"]]
            native.effects(layer, entry, fps, multiplier, offset)
            if entry.get("shimmer") and not entry.get("motionEffects"):
                mattes[entry["k"]] = native.shimmer(comp, layer, entry, fps)
            advance()
        for entry in nodes:
            layer = comp.add_null(comp.duration)
            if "inF" in entry:
                layer_span(layer, entry, fps)
                layer.enabled = entry.get("enabled", True)
            layer.name, layer.shy = entry["label"], entry.get("shy", False)
            layer.label = entry["labelColor"]
            layers[entry["k"]] = layer
            apply_transform(layer, entry, fps)
            if entry.get("shearPart"):
                native.shear(layer, entry, fps)
            advance()
        for entry in contents["layers"] + nodes:
            if entry.get("parent"):
                layers[entry["k"]].set_parent_with_jump(layers[entry["parent"]])
                if matte := mattes.get(entry["k"]):
                    matte.set_parent_with_jump(layers[entry["parent"]])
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
                f"var end={entry['start']+entry['dur']};\n"
                "var a=Math.min(1,f?(time-inPoint)/f:1)*Math.min(1,g?(end-time)/g:1);\n"
                "var d=20*Math.log(Math.max(1e-5,a))/Math.LN10; [value[0]+d,value[1]+d];"
            )
        layer.move_to_end()
        advance()
    path = output / filename
    temporary = output / f".python-{uuid4().hex}.aep"
    try:
        project.save(temporary)
        advance()
        progress("checking-aep")
        readback = parse(temporary).project
        verify_shots(shots, readback)
        _verify_layers([*comps.values(), *shots, *text_sources], readback)
        if graded:
            main = next(comp for comp in readback.compositions if comp.id == comps["main"].id)
            for layer in main.layers:
                if layer.id in graded:
                    effect, settings = graded.pop(layer.id)
                    effect.verify(layer, settings)
            if graded:
                raise RuntimeError("AE 工程缺少调色效果。")
        referenced = [Path(item.file) for item in readback.items.values() if isinstance(item, FootageItem) and item.file]
        if len(referenced) != len(media) or any(not file.is_file() for file in referenced):
            raise RuntimeError("AEP 素材回读校验失败。")
        report.update(compositions=len(comps) + len(shots) + len(text_sources), media=len(media))
        atomic_json(compiled / "export-report.json", report)
        reports = [(compiled / "export-report.json", output / "export-report.json")]
        sidecar = "assets/color/handoff.json"
        if (compiled / sidecar).is_file():
            reports.append((compiled / sidecar, output / sidecar))
        if before_publish:
            before_publish()
        publish_with_reports(temporary, path, reports, replace=not exclusive)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def export_direct(project, root: Path, *, progress, before_publish=None, delivery=None, output_dir=None,
                  editable=True, filename="project.aep", exclusive=False):
    if not editable and needs_sidecar(project):
        raise ValueError("调色或 AI 效果需要附带交接文件，请选择可编辑分层。")
    output = output_dir or (delivery or project_delivery_directory(root)) / "after-effects" / "direct"
    if Path(filename).name != filename or Path(filename).suffix.lower() != ".aep":
        raise ValueError("AE 文件名无效")
    output.parent.mkdir(parents=True, exist_ok=True)
    if exclusive and output.exists():
        raise FileExistsError(f"导出目录已存在：{output.name}")
    # Stage on the destination volume so a large media handoff needs no
    # second copy, even if the project and the delivery use different drives.
    with TemporaryDirectory(prefix=".studio-aep-", dir=output.parent) as temporary:
        compiled = Path(temporary)
        progress("packaging")
        compiler = DirectCompiler(project, root, compiled, editable=editable)
        compiler.previous_assets = None if exclusive else output / "assets"
        manifest = compiler.compile(progress=lambda done, total: progress("packaging", done, total))
        curves, mixers = {}, {}
        sidecar = collect_color(project, root, compiled, color_layers=compiler.color_layers,
                                curves=curves, mixers=mixers)
        if not sidecar and not exclusive:
            # A CLI re-export can remove the last grade. Clear the previous
            # program-generated instructions as part of the same publication.
            previous = output / "assets/color/handoff.json"
            if previous.is_file() and not previous.is_symlink() and previous.stat().st_size < 16 * 1024**2:
                with suppress(OSError, ValueError, AttributeError):
                    prior = json.loads(previous.read_text(encoding="utf-8"))
                    if str(prior.get("note", "")).startswith("AE 使用独立原片。"):
                        atomic_json(compiled / "assets/color/handoff.json",
                                    {"note": "本次导出没有额外调色或 AI 处理。", "layers": [], "adjustments": []})
        counts = {}
        for comp in compiler.project.compositions.values():
            for layer in comp.layers:
                counts[layer.type] = counts.get(layer.type, 0) + 1
        aligned = [dict(assetId=k, original=m["originalSrc"], file=m["src"], fps=24)
                   for k, m in compiler.media.items() if "originalSrc" in m]
        report = {"engine": "direct" if editable else "compat", "editable": editable, "colorSidecar": sidecar,
                  "alignedSources": aligned, "nativeCurves": list(curves), "nativeMixers": list(mixers),
                  "layers": counts, "audioTracks": len(manifest["audio"]),
                  "bakedLayers": compiler.baked, "notes": list(dict.fromkeys(compiler.notes))}
        with stage_assets(compiled, output, progress, exclusive=exclusive):
            progress("writing-aep")
            faces = compiler.registry.postscript.values()
            with native.font_index(faces) if manifest["fonts"] else nullcontext():
                path = write_aep(manifest, compiled, output, progress, before_publish,
                                 filename=filename, report=report, exclusive=exclusive, curves=curves, mixers=mixers)
    return {"aep": str(path), **report}
