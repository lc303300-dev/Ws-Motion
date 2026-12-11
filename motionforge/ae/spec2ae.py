"""Compile MotionForge 1.0 into the native ExtendScript builder's manifest."""

import hashlib
import math
import os
import re
import shutil
import uuid
from pathlib import Path

import av
import numpy as np
import skia
from PIL import Image

from motionforge.ae.precomp import restructure_for_ae
from motionforge.core.easing import ease_parts
from motionforge.core.font_registry import FontRegistry, font_info, installed_fonts
from motionforge.core.paths import contours
from motionforge.core.text_shaper import TextShaper
from motionforge.export.ffmpeg_pipe import frame_count
from motionforge.io import atomic_json, atomic_text
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Composition, Keys, Layer, Project, Transform, resolve_asset


def track(value, fps, scale=(1.0,), *, scalar=True):
    def convert(sample):
        values = (sample,) if scalar else sample
        return [v * s for v, s in zip(values, scale, strict=True)]

    if not isinstance(value, Keys):
        return {"v": convert(value)}
    keys = []
    for key in value.k:
        kind, parameters = ease_parts(key.ease)
        line = [key.t * fps, convert(key.v)]
        if kind == "cubic":
            line.append([parameters] * len(scale))
        elif kind in {"bounce", "elastic"}:
            amplitude, period = parameters or (1.0, .3)
            line.append({"fx": {"n": kind, "type": "out", "a": max(1, amplitude), "p": period}})
        elif kind == "hold":
            line.append({"hold": True})
        elif kind == "loop":
            line.append({"fx": {"n": "loop", "type": "out", "a": parameters[0] if parameters else 1, "p": 0}})
        keys.append(line)
    result = {"k": keys, "e": True}
    if value.loop and len(keys) > 1:
        length = keys[-1][0] - keys[0][0]
        result["loop"] = [[keys[0][0], length, length, int(value.loop == "pingpong"), 1e9]]
    return result


def transform_fields(transform, fps, glyph_scale=(1, 1)):
    return {"px": track(transform.x, fps), "py": track(transform.y, fps), "org": transform.anchor,
            "scale": track(transform.scale, fps, glyph_scale, scalar=False), "rot": track(transform.rotation, fps),
            "op": track(transform.opacity, fps)}


def rgba(value):
    unpacked = [channel / 255 for channel in bytes.fromhex(value[1:])]
    return unpacked if len(unpacked) == 4 else [*unpacked, 1.0]


def geometry(source):
    structure, flat = [], []
    for contour in contours(source):
        vertices = [contour.start]
        before = [contour.start]
        after = []
        for a, b, end in contour.curves:
            after.append(a)
            if contour.closed and end == contour.start and len(after) == len(contour.curves):
                before[0] = b
            else:
                vertices.append(end)
                before.append(b)
        if len(after) < len(vertices):
            after.append(vertices[-1])
        structure.append([len(vertices), int(contour.closed)])
        flat.extend(component for collection in (vertices, before, after) for point in collection for component in point)
    return structure, flat


def basis(matrix):
    """Factor any affine into two native rotations and a signed nonuniform scale."""
    a, b, c, d, dx, dy = matrix
    left, singular, right = np.linalg.svd(np.array([[a, c], [b, d]], dtype=float))
    if np.linalg.det(left) < 0:
        left[:, 1] *= -1
        singular[1] *= -1
    if np.linalg.det(right) < 0:
        right[1, :] *= -1
        singular[1] *= -1
    angle = lambda mat: math.degrees(math.atan2(mat[1, 0], mat[0, 0]))
    return (Transform(x=dx, y=dy, rotation=angle(left), scale=tuple(singular * 100)),
            Transform(rotation=angle(right)))


class Compiler:
    def __init__(self, project: Project, root: Path, output: Path):
        self.source_project = project
        self.project, self.comp_meta, self.start_offsets, restructure_notes = restructure_for_ae(project)
        self.root = root
        self.output = output
        self.fps = self.project.meta.fps
        self.registry = FontRegistry(self.project, root)
        self.shaper = TextShaper(self.registry)
        self.notes = [*self.project.aeOnlyHints, *restructure_notes]
        self.fonts = {}
        self.media = {}
        self.layer_progress = None

    def copied(self, asset_id):
        if asset_id in self.media:
            return self.media[asset_id]
        asset = self.project.assets[asset_id]
        src = resolve_asset(self.root, asset.src)
        with src.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()[:20]
        dest = self.output / "assets" / (digest + src.suffix.lower())
        if not dest.exists():
            tmp = dest.with_name(dest.name + f".{uuid.uuid4().hex}.tmp")
            try:
                shutil.copyfile(src, tmp)
                os.replace(tmp, dest)
            finally:
                tmp.unlink(missing_ok=True)
        info = {"src": dest.relative_to(self.output).as_posix(), "assetName": src.name, "assetKind": asset.type}
        if asset.type == "image":
            with Image.open(src) as photo:
                info.update(nw=photo.width, nh=photo.height)
        elif asset.type == "video":
            with av.open(str(src)) as video:
                stream = video.streams.video[0]
                duration = (float(stream.duration * stream.time_base) if stream.duration else
                            (video.duration or 0) / 1_000_000)
                info.update(nw=stream.width, nh=stream.height, sourceFps=float(stream.average_rate or asset.fps or 30),
                            sourceDuration=duration)
        self.media[asset_id] = info
        return info

    def native_text(self, layer):
        entry = self.project.fonts[layer.fontId]
        weight = layer.fontWeight or (700 if "bold" in entry.family.casefold() else 400)
        wanted = entry.aePostScriptName
        selected = self.registry.selection(layer.fontId, layer.text, layer.preferFullFont)[0][0]
        discovered = wanted or selected.ae_name or font_info(selected)[1]
        installed = installed_fonts()
        actual = discovered
        if not discovered or discovered.casefold() not in installed:
            category = "serif" if "serif" in entry.family.lower() else "sans"
            fallback = "SimSun" if category == "serif" else "MicrosoftYaHei"
            actual = next((face.ae_name for name in entry.fallbacks
                           if (face := installed.get(name.casefold())) and face.ae_name), fallback)
            self.notes.append(f"{layer.id}: install {discovered or entry.family}. This build uses {actual}.")
        if layer.source_positions:
            self.notes.append(f"{layer.id}: native editable text uses line layout. Set aeFallback to bake exact positioned glyphs.")
        if layer.maxWidth:
            self.notes.append(f"{layer.id}: explicit line breaks give the closest editable AE layout.")
        ident = layer.fontId + "|" + str(weight) + "|normal"
        self.fonts[ident] = {"css": ident, "ps": actual, "family": entry.family, "cssFamily": entry.family,
                             "weight": weight, "italic": False, "style": "Bold" if weight >= 650 else "Regular",
                             "cjk": any(ord(ch) > 0x2E80 for ch in layer.text),
                             "category": "serif" if "serif" in entry.family.lower() else "sans", "file": entry.file}
        layout = self.shaper.layout(layer)
        bounds = layout.bounds
        doc = {"ff": layer.fontId, "fw": weight, "fst": "normal", "fs": layer.fontSize,
               "col": rgba(layer.fill or "#FFFFFF")[:3], "alpha": rgba(layer.fill or "#FFFFFF")[3],
               "ls": layer.letterSpacing / layer.fontSize, "txt": layer.text,
               "tw": bounds[2] - bounds[0], "justify": layer.align, "leading": layer.lineHeight * layer.fontSize}
        result = {"doc0": doc, "plan": {"mode": "static", "txt": layer.text}}
        if layer.textAnimator:
            text_anim = layer.textAnimator
            blocks = 1 + max((glyph.block for glyph in layout.glyphs), default=0)
            result["textAnimator"] = {"by": text_anim.by, "start": layer.start + text_anim.start,
                                      "stagger": text_anim.stagger, "duration": text_anim.duration, "count": blocks,
                                      "offset": [text_anim.initial.x, text_anim.initial.y],
                                      "opacity": text_anim.initial.opacity, "ease": text_anim.ease}
        if layer.shimmer and layer.shimmer.enabled:
            shine = layer.shimmer
            angle = math.radians(shine.angle)
            ux, uy = math.cos(angle), math.sin(angle)
            points = [(x, y) for x in (bounds[0], bounds[2]) for y in (bounds[1], bounds[3])]
            projections = [x * ux + y * uy for x, y in points]
            reverse = [-x * uy + y * ux for x, y in points]
            begin = min(projections) - shine.width / 2
            travel = max(projections) - min(projections) + shine.width
            center = (min(reverse) + max(reverse)) / 2
            progress = track(shine.progress, self.fps)

            def horizontal(p):
                return (begin + p * travel) * ux - center * uy

            def vertical(p):
                return (begin + p * travel) * uy + center * ux

            result["shimmer"] = {"w": shine.width, "h": (max(reverse) - min(reverse)) * 1.2,
                                 "angle": shine.angle, "peak": [*rgba(shine.color)[:3], shine.opacity],
                                 "cx": mapped(progress, horizontal), "cy": mapped(progress, vertical)}
        return result

    def _label_color(self, layer: Layer) -> int:
        if layer.type == "precomp":
            info = self.comp_meta.get(layer.compId)
            return 15 if info and info.kind == "scene" else 5
        if layer.type == "video":
            return 8
        if layer.type == "text":
            return 1
        if layer.type == "shape":
            return 2
        if layer.type == "solid":
            return 12
        if layer.type == "image":
            name = (layer.name or "").lower()
            if "拖影" in name or layer.id.endswith("-blur") or layer.id.endswith("-motion"):
                return 4
            if "暗衬" in name or "渐层" in name or "scrim" in layer.id:
                return 12
            return 3
        return 0

    def layer(self, layer, comp, comp_cid, nodes):
        if layer.aeFallback == "bake_png":
            return self.bake(layer, comp)
        xf = layer.transform
        parent = layer.parent
        skew = xf.skew
        if layer.baseMatrix is not None or skew != 0:
            lead = layer.id + "::transform"
            nodes.append({"k": lead, "label": f"{layer.name or layer.id} motion", "parent": parent,
                          "shy": True, "labelColor": 6,
                          **transform_fields(xf.model_copy(update={"skew": 0, "opacity": 100}), self.fps)})
            parent, tail = lead, Transform()
            if skew != 0:
                # The animated skew is kept on a native slider; two child nulls express the exact shear.
                nodes[-1].update(org=(0, 0), scale={"v": [100, 100]})
                shear_left, shear_right = layer.id + "::shear-left", layer.id + "::shear-right"
                nodes.extend([
                    {"k": shear_left, "label": "Skew", "parent": parent, "shear": track(skew, self.fps),
                     "shearPart": "left", "shy": True, "labelColor": 6, **transform_fields(Transform(), self.fps)},
                    {"k": shear_right, "label": "Skew basis", "parent": shear_left, "shearParent": shear_left,
                     "shearPart": "right", "shy": True, "labelColor": 6, **transform_fields(Transform(), self.fps)},
                ])
                scale_id = layer.id + "::scaling"
                nodes.append({"k": scale_id, "label": "Scale and anchor", "parent": shear_right,
                              "shy": True, "labelColor": 6,
                              **transform_fields(Transform(scale=xf.scale, anchor=xf.anchor), self.fps)})
                parent = scale_id
            if layer.baseMatrix is not None:
                first, tail = basis(layer.baseMatrix)
                key = layer.id + "::basis"
                nodes.append({"k": key, "label": f"{layer.name or layer.id} affine", "parent": parent,
                              "shy": True, "labelColor": 6, **transform_fields(first, self.fps)})
                parent = key
            xf = tail.model_copy(update={"opacity": xf.opacity})
        if layer.type == "text" and layer.positionedText:
            first = layer.positionedText[0]
            key = layer.id + "::text-origin"
            nodes.append({"k": key, "label": f"{layer.name or layer.id} text transform", "parent": parent,
                          "shy": True, "labelColor": 6,
                          **transform_fields(xf.model_copy(update={"opacity": 100}), self.fps)})
            xf = Transform(x=first.x * layer.glyphScale[0], y=first.baseline * layer.glyphScale[1], opacity=xf.opacity)
            parent = key
        common = {"k": layer.id, "label": layer.name or layer.id, "parent": parent,
                  "inF": layer.start * self.fps, "outF": (layer.out or comp.duration) * self.fps,
                  "enabled": layer.enabled, "labelColor": self._label_color(layer),
                  **transform_fields(xf, self.fps, layer.glyphScale if layer.type == "text" else (1, 1))}
        if layer.type == "null":
            nodes.append(common)
            return None
        self.notes.extend(f"{layer.id}: {hint}" for hint in layer.aeOnlyHints)
        common["masks"] = [{"structure": struct, "flat": flat, "inverted": mask.inverted}
                           for mask in layer.masks for struct, flat in [geometry(mask.path)]]
        effect_list = []
        for effect in layer.effects:
            alpha = rgba(effect.color)
            radius = effect.radius if effect.radius is not None else effect.blur
            if effect.type == "blur":
                common["blur"] = {"v": [radius / 2]}
            elif effect.type in {"shadow", "drop_shadow", "glow"}:
                direction = math.radians(effect.angle)
                distance = 0 if effect.type == "glow" else effect.distance
                shadow = [distance * math.cos(direction), distance * math.sin(direction), radius / 2, 0,
                          *alpha[:3], alpha[3] * effect.opacity]
                if "soft" not in common:
                    common["soft"] = {"v": shadow}
                else:
                    common["fds"] = {"v": shadow}
            else:
                effect_list.append({**effect.model_dump(), "rgb": alpha[:3], "rgb2": rgba(effect.color2)[:3]})
        common["motionEffects"] = effect_list
        if layer.type == "solid":
            w, h = layer.width or comp.width, layer.height or comp.height
            common.update(t="box", size={"v": [w, h]}, r={"v": [0]}, bg={"v": rgba(layer.fill or "#FFFFFF")},
                          border={"v": [0, 0, 0, 0, 0]}, outline={"v": [0, 0, 0, 0, 0]}, dash={"v": 0})
        elif layer.type == "shape":
            struct, flat = geometry(layer.path)
            item = {"name": layer.name or layer.id, "struct": struct, "geom": {"v": flat}, "op": {"v": [100]},
                    "fr": 2 if layer.fillRule == "evenodd" else 1}
            if layer.fill:
                item["fill"] = {"v": rgba(layer.fill)}
            if layer.stroke:
                s = layer.stroke
                item.update(stroke={"v": rgba(s.color)}, sw={"v": [s.width]}, ml=4,
                            cap={"butt": 1, "round": 2, "square": 3}[s.cap],
                            join={"miter": 1, "round": 2, "bevel": 3}[s.join])
                if s.dash:
                    if len(s.dash) > 6:
                        self.notes.append(f"{layer.id}: AE supports three native dash/gap pairs.")
                    item["dash"] = {"arr": s.dash, "off": s.dashOffset}
            if layer.trim:
                item["trim"] = {"s": track(layer.trim.start, self.fps), "e": track(layer.trim.end, self.fps),
                                "o": track(layer.trim.offset, self.fps)}
            common.update(t="vsvg", items=[item])
        elif layer.type in {"image", "video"}:
            source = self.copied(layer.assetId)
            fit = layer.fit or ("cover" if layer.type == "video" else "native")
            w = layer.width or (source["nw"] if fit == "native" else comp.width)
            h = layer.height or (source["nh"] if fit == "native" else comp.height)
            common.update(t=layer.type, w=w, h=h, fit="fill" if fit in {"stretch", "native"} else fit,
                          opos=["center", "center"], r=0, **source)
            if layer.type == "video":
                common.update(vstart=layer.start, mediaStart=layer.mediaStart, rate=layer.playbackRate, loop=layer.loop,
                              vdur=(layer.out or comp.duration) - layer.start, muted=True)
        elif layer.type == "precomp":
            shifted_start = self.start_offsets.get((comp_cid, layer.id))
            start_time = shifted_start if shifted_start is not None else layer.start
            media_start = 0 if shifted_start is not None else layer.mediaStart
            common.update(t="comp", cid=layer.compId, collapse=layer.collapse, startF=start_time * self.fps,
                          mediaStart=media_start, rate=layer.playbackRate, loop=layer.loop)
        elif layer.type == "text":
            common.update(t="text", **self.native_text(layer))
        return common

    def bake(self, layer: Layer, comp: Composition, *, cache_key=""):
        digest = hashlib.sha256((cache_key + layer.model_dump_json()).encode("utf-8")).hexdigest()[:20]
        directory = self.output / "assets" / ("baked-" + digest)
        directory.mkdir(exist_ok=True)
        # Preserve every parent transform in the isolated rendering.
        parents = set()
        index = {item.id: item for item in comp.layers}
        current = layer.parent
        while current:
            parents.add(current)
            current = index[current].parent
        keep = [item.model_copy(update={"type": "null"}) if item.id in parents else item for item in comp.layers
                if item.id == layer.id or item.id in parents]
        baked_comp = comp.model_copy(update={"layers": keep})
        canvas = {"width": comp.width, "height": comp.height}
        meta = self.project.meta.model_copy(update={"renderCanvas": self.project.meta.renderCanvas.model_copy(update=canvas)})
        isolated = self.project.model_copy(update={"compositions": {**self.project.compositions, "bake": baked_comp},
                                                  "meta": meta})
        count = frame_count(comp.duration, self.fps)
        with Renderer(isolated, self.root) as renderer:
            for index in range(count):
                surface, _ = renderer.render(index / self.fps, alpha=True, composition="bake")
                image = surface.makeImageSnapshot().encodeToData(skia.kPNG, 100)
                (directory / f"f_{index:05d}.png").write_bytes(bytes(image))
                if self.layer_progress:
                    self.layer_progress((index + 1) / count)
        self.notes.append(f"{layer.id}: explicit PNG fallback, {count} frames in {directory.name}.")
        return {"t": "seq", "k": layer.id, "label": layer.name or layer.id, "labelColor": 11,
                "dir": directory.relative_to(self.output).as_posix(),
                "pngs": count, "seqFps": self.fps, "inF": 0, "outF": count,
                **transform_fields(Transform(), self.fps)}

    def compile(self, *, progress=None):
        self.output.mkdir(parents=True, exist_ok=True)
        (self.output / "assets").mkdir(exist_ok=True)
        (self.output / "comp").mkdir(exist_ok=True)
        comp_records, audio = [], []
        total = (sum(len(comp.layers) + 1 for comp in self.project.compositions.values())
                 + len(self.project.audio.tracks) + 1)
        done = 0
        bg = "rgba(0,0,0,0)" if self.project.meta.transparent else "rgb(" + ",".join(
            str(channel) for channel in bytes.fromhex(self.project.meta.backgroundColor[1:7])) + ")"
        main = self.project.compositions["main"]
        target = self.project.meta.renderCanvas
        flat = not any(layer.type == "precomp" and layer.enabled and layer.aeFallback is None for layer in main.layers)
        wrapped = flat or (target.width, target.height) != (main.width, main.height)
        root = "__motionforge_output" if wrapped else "main"
        while wrapped and root in self.project.compositions:
            root += "_"
        for cid, comp in self.project.compositions.items():
            nodes = []
            layers = []
            for layer in comp.layers:
                self.layer_progress = (lambda fraction, done=done: progress(done + fraction, total)) if progress else None
                record = self.layer(layer, comp, cid, nodes)
                if record is not None:
                    layers.append(record)
                done += 1
                if progress:
                    progress(done, total)
            self.layer_progress = None
            filename = "comp/" + hashlib.sha256(cid.encode("utf-8")).hexdigest()[:20] + ".json"
            atomic_json(self.output / filename, {"layers": layers, "nodes": nodes, "clips": []}, ascii_only=True)
            info = self.comp_meta.get(cid)
            if cid == root:
                label, folder = "Output" if wrapped else (self.project.meta.title or "Master"), "master"
            elif flat and cid == "main":
                label, folder = "主画面", "components"
            elif info:
                label, folder = info.label, info.folder
            else:
                label, folder = cid, "components"
            comp_records.append({"cid": cid, "label": label, "folder": folder, "hideShy": True,
                                 "parent": cid != root, "file": filename,
                                 "w": comp.width, "h": comp.height, "frames": frame_count(comp.duration, self.fps),
                                 "bg": bg if cid == root else "rgba(0,0,0,0)"})
            done += 1
            if progress:
                progress(done, total)
        if wrapped:
            factor = min(target.width / main.width, target.height / main.height)
            fit = Transform(x=(target.width - main.width * factor) / 2, y=(target.height - main.height * factor) / 2,
                            scale=(factor * 100, factor * 100))
            layer = {"t": "comp", "cid": "main", "k": "design", "label": "主画面" if flat else "Design canvas",
                     "collapse": True, "labelColor": 15,
                     "startF": 0, "inF": 0, "outF": frame_count(self.project.meta.duration, self.fps),
                     **transform_fields(fit, self.fps)}
            filename = "comp/output.json"
            atomic_json(self.output / filename, {"layers": [layer], "clips": []}, ascii_only=True)
            comp_records.append({"cid": root, "label": "Output", "folder": "master", "hideShy": True,
                                 "parent": False, "file": filename, "w": target.width,
                                 "h": target.height, "frames": frame_count(self.project.meta.duration, self.fps), "bg": bg})
        for entry in self.project.audio.tracks:
            if entry.start < self.project.meta.duration:
                audio.append({"cid": root, "id": entry.id, "file": self.copied(entry.assetId)["src"],
                              "assetName": self.copied(entry.assetId)["assetName"],
                              "label": entry.id, "labelColor": 9, "precomp": "SFX" if entry.group == "SFX" else None,
                              **entry.model_dump(), "vol": 10 ** (entry.gainDb / 20)})
            done += 1
            if progress:
                progress(done, total)
        project_title = re.sub(r"[\\/]+", " ", self.project.meta.title or "MotionForge").strip() or "MotionForge"
        manifest = {"project": project_title, "root": root, "fps": self.fps, "comps": comp_records,
                    "duration": self.project.meta.duration, "fonts": list(self.fonts.values()), "audio": audio,
                    "width": target.width, "height": target.height}
        atomic_json(self.output / "manifest.json", manifest, ascii_only=True)
        atomic_text(self.output / "export_report.txt", "\n".join(dict.fromkeys(self.notes)) + "\n" if self.notes else "Native export\n")
        if progress:
            progress(total, total)
        return manifest


def mapped(spec, fn):
    if "v" in spec:
        return {"v": [fn(spec["v"][0])]}
    return {**spec, "k": [[row[0], [fn(row[1][0])], *row[2:]] for row in spec["k"]]}
