"""Compile MotionForge 1.0 into the native ExtendScript builder's manifest."""

import hashlib
import io
import math
import os
import re
import subprocess
import tempfile
import uuid
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import skia
from PIL import Image

from motionforge.ae.precomp import restructure_for_ae
from motionforge.core.camera_sync import Capture
from motionforge.core.easing import ease_parts
from motionforge.core.font_registry import FontRegistry, font_info
from motionforge.core.animation import animation_end, components, needs_sampling, tracks
from motionforge.core.paths import CubicPen, contours, skia_path
from motionforge.core.text_shaper import TextShaper
from motionforge.core.cadence import cadence_24
from motionforge.core.timebase import frame_count
from motionforge.io import atomic_json, atomic_text, replace_file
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
    anchor = transform.anchor
    return {"px": track(transform.x, fps), "py": track(transform.y, fps),
            "org": track(anchor, fps, (1, 1), scalar=False) if isinstance(anchor, Keys) else anchor,
            "scale": track(transform.scale, fps, glyph_scale, scalar=False), "rot": track(transform.rotation, fps),
            "op": track(transform.opacity, fps)}


def rgba(value):
    unpacked = [channel / 255 for channel in bytes.fromhex(value[1:])]
    return unpacked if len(unpacked) == 4 else [*unpacked, 1.0]


def effect_record(effect, fps):
    color = rgba(effect.color)
    record = dict(type=effect.type, rgb=color[:3])
    opacity = track(effect.opacity, fps, (color[3],))
    radius = effect.radius if effect.radius is not None else effect.blur
    if effect.type == "blur":
        record.update(radius=track(radius, fps))
    elif effect.type in {"shadow", "drop_shadow", "glow"}:
        distance = 0 if effect.type == "glow" else effect.distance
        record.update(opacity=opacity, radius=track(radius, fps, (.5,)),
                      angle=mapped(track(effect.angle, fps), lambda v: v + 90),
                      distance=track(distance, fps))
    elif effect.type == "hue_saturation":
        record.update(hue=track(effect.hue, fps), saturation=track(effect.saturation, fps, (100,)))
    else:
        record.update(opacity=opacity)
        if effect.type == "ramp":
            record.update(start=effect.start, end=effect.end, rgb2=rgba(effect.color2)[:3])
    return record


def geometry(source):
    return contour_data(contours(source))


def contour_data(parts):
    structure, flat = [], []
    for contour in parts:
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


def native_masks(masks):
    if all(len(contours(m.path)) == 1 for m in masks):
        return [dict(structure=s, flat=f, inverted=m.inverted)
                for m in masks for s, f in [geometry(m.path)]]
    result = None
    for mask in masks:
        path = skia.Path(skia_path(mask.path))
        if mask.inverted:
            path.toggleInverseFillType()
        result = path if result is None else skia.Op(result, path, skia.PathOp.kIntersect_PathOp)
    # Simplify gives even/odd boundaries. XOR restores islands and holes in any order.
    path = skia.Simplify(result)
    inverse = path.isInverseFillType()
    pen = CubicPen()
    for verb, points in path:
        pts = [(p.x(), p.y()) for p in points]
        if verb == skia.Path.kMove_Verb:
            pen.moveTo(pts[0])
        elif verb == skia.Path.kLine_Verb:
            pen.lineTo(pts[-1])
        elif verb == skia.Path.kQuad_Verb:
            pen.qCurveTo(*pts[1:])
        elif verb == skia.Path.kCubic_Verb:
            pen.curveTo(*pts[1:])
        elif verb == skia.Path.kClose_Verb:
            pen.closePath()
        else:
            raise ValueError("Unsupported mask segment")
    if not pen.contours:
        return [] if inverse else [dict(empty=True)]
    structure, flat = contour_data(pen.contours)
    return [dict(structure=structure, flat=flat, inverted=inverse, evenOdd=True)]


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


def _layer_local_content_is_static(layer: Layer) -> bool:
    return (layer.type in {"text", "shape", "image", "solid"} and not layer.textAnimator
            and not any(next(tracks(obj), None) for obj in components(layer)
                        if not isinstance(obj, Transform)))


def _ancestors(layer, comp):
    by_id = {item.id: item for item in comp.layers}
    while layer.parent is not None:
        layer = by_id[layer.parent]
        yield layer


def _layer_is_static_in_comp(layer: Layer, comp: Composition) -> bool:
    return (_layer_local_content_is_static(layer) and not any(
        next(tracks(obj.transform), None) for obj in (layer, *_ancestors(layer, comp))))


def _layer_animation_end(layer: Layer, comp: Composition) -> float | None:
    end = animation_end(layer)
    if end is None:
        return None
    for parent in _ancestors(layer, comp):
        for _, curve in tracks(parent.transform):
            if curve.loop:
                return None
            end = max(end, curve.k[-1].t)
    return end


def _encode_fast_png(surface: skia.Surface) -> bytes:
    w, h = surface.width(), surface.height()
    buf = bytearray(w * h * 4)
    info = skia.ImageInfo.Make(w, h, skia.kRGBA_8888_ColorType, skia.kUnpremul_AlphaType)
    if not surface.readPixels(info, buf, w * 4):
        return bytes(surface.makeImageSnapshot().encodeToData(skia.kPNG, 90))
    bio = io.BytesIO()
    Image.frombuffer("RGBA", (w, h), buf, "raw", "RGBA", 0, 1).save(bio, format="PNG", compress_level=1)
    return bio.getvalue()


class Compiler:
    def __init__(self, project: Project, root: Path, output: Path, *, editable=False):
        from motionforge.export.compatibility import require_editable
        require_editable(project, "ae")
        self.source_project = project
        self.editable = editable
        if editable:
            # Leave authored compositions and layer order intact, including flat scenes.
            self.project, self.comp_meta, self.start_offsets, restructure_notes = project, {}, {}, []
        else:
            self.project, self.comp_meta, self.start_offsets, restructure_notes = restructure_for_ae(project)
        self.root = root
        self.output = output
        self.fps = self.project.meta.fps
        self.registry = FontRegistry(self.project, root)
        self.shaper = TextShaper(self.registry)
        self.notes = [*self.project.aeOnlyHints, *restructure_notes]
        self.fonts = {}
        self.media = {}
        self.snapshots = {}
        self.previous_assets = None
        self.camera_sync = False
        self.layer_progress = None
        self._sprite_renderer = None
        self._bake_run = uuid.uuid4().hex
        self._bake_ids = {}
        for cid, comp in self.project.compositions.items():
            if editable:
                parents = {layer.parent for layer in comp.layers}
                self._bake_ids[cid] = set()
                for layer in comp.layers:
                    if layer.aeFallback != "bake_png":
                        continue
                    if layer.id in parents or layer.type in {"precomp", "null"}:
                        self.notes.append(f"{cid}/{layer.id} 保留父级和子图层，未合并为视频。")
                    else:
                        self._bake_ids[cid].add(layer.id)
                continue
            ids = {layer.id for layer in comp.layers if layer.aeFallback == "bake_png" or needs_sampling(layer)}
            if ids:
                children = {}
                for layer in comp.layers:
                    children.setdefault(layer.parent, []).append(layer.id)
                pending = list(ids)
                while pending:
                    for child in children.get(pending.pop(), ()):
                        if child not in ids:
                            ids.add(child)
                            pending.append(child)
            self._bake_ids[cid] = ids

    @staticmethod
    def _signature(src):
        stat = src.stat()
        return stat.st_size, stat.st_mtime_ns, stat.st_ino

    def _snapshot(self, src, *, camera=False):
        """Hash while collecting a private copy. Never link back to a mutable take."""
        key = src, camera
        signature = self._signature(src)
        if key in self.snapshots:
            old, dest = self.snapshots[key]
            if old != signature:
                raise ValueError(f"素材在导出期间发生变更：{src.name}")
            return dest
        directory = self.output / "assets"
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / f".{uuid.uuid4().hex}.tmp"
        digest = hashlib.sha256()
        try:
            with src.open("rb") as source, tmp.open("xb") as target:
                while block := source.read(4 * 1024**2):
                    digest.update(block)
                    target.write(block)
                    if self.layer_progress and signature[0] > len(block):
                        self.layer_progress(.9 * source.tell() / signature[0])
            if signature != self._signature(src) or tmp.stat().st_size != signature[0]:
                raise ValueError(f"素材在导出期间发生变更：{src.name}")
            name = src.name if camera else digest.hexdigest()[:20] + src.suffix.lower()
            dest = self._store_asset(tmp, name, digest)
            self.snapshots[key] = signature, dest
            return dest
        finally:
            tmp.unlink(missing_ok=True)

    def _store_asset(self, tmp, name, digest):
        directory = tmp.parent
        dest = directory / name
        # A repeated export may encounter an edited or damaged handoff.
        # Preserve that file and point the new AEP at a verified copy.
        for parent in (directory, self.previous_assets):
            if parent is None:
                continue
            previous = parent / name
            if not (previous.exists() or previous.is_symlink()):
                continue
            if not previous.is_symlink() and previous.is_file() and previous.stat().st_size == tmp.stat().st_size:
                with previous.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").digest() == digest.digest():
                        return dest
            dest = directory / (digest.hexdigest()[:20] + "-" + uuid.uuid4().hex[:8] + dest.suffix)
            break
        replace_file(tmp, dest)
        return dest

    def _aligned_asset(self, source):
        from motionforge.export.cadence import align_24

        tmp = self.output / "assets" / f".{uuid.uuid4().hex}.mp4"
        try:
            align_24(source, tmp, lambda: self.layer_progress(.95) if self.layer_progress else None)
            with tmp.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256")
            return self._store_asset(tmp, f"{source.stem}-24fps.mp4", digest)
        finally:
            tmp.unlink(missing_ok=True)

    def copied(self, asset_id):
        if asset_id in self.media:
            return self.media[asset_id]
        asset = self.project.assets[asset_id]
        if asset.sourceKey:
            from motionforge.core.cut_color import original
            src = original(self.root, asset)
        else:
            src = resolve_asset(self.root, asset.src)
        dest = self._snapshot(src)
        collected = dest if dest.is_file() else self.previous_assets / dest.name
        info = {"src": dest.relative_to(self.output).as_posix(), "assetName": src.name, "assetKind": asset.type}
        if asset.type == "image":
            with Image.open(collected) as photo:
                info.update(nw=photo.width, nh=photo.height)
        elif asset.type == "video":
            with av.open(str(collected)) as video:
                stream = video.streams.video[0]
                duration = (float(stream.duration * stream.time_base) if stream.duration else
                            (video.duration or 0) / 1_000_000)
                info.update(nw=stream.width, nh=stream.height, sourceFps=float(stream.average_rate or asset.fps or 30),
                            sourceDuration=duration)
                if cadence_24(collected, stream):
                    aligned = self._aligned_asset(collected)
                    info.update(sourceFps=24.0, sourceDuration=stream.frames / 24,
                                originalSrc=info["src"], src=aligned.relative_to(self.output).as_posix())
                    self.notes.append(f"{src.name} 按逐帧时间戳对齐 24 fps，原片及未重编码的对齐版均在 assets。")
                if asset.cameraSync:
                    path = resolve_asset(self.root, asset.cameraSync)
                    capture = Capture.load(path, src, stream.width, stream.height, info["sourceFps"], stream.frames)
                    if not 1 <= capture.fps <= 99:
                        raise ValueError("AE camera sync requires 1–99 fps")
                    snapshot = self._snapshot(path, camera=True)
                    info["cameraSync"] = snapshot.relative_to(self.output).as_posix()
                    info["straightAlpha"] = True
                    self.camera_sync = True
        self.media[asset_id] = info
        return info

    def native_text(self, layer):
        entry = self.project.fonts[layer.fontId]
        weight = layer.fontWeight or (700 if "bold" in entry.family.casefold() else 400)
        wanted = entry.aePostScriptName
        selected = self.registry.selection(layer.fontId, layer.text, layer.preferFullFont)[0][0]
        chosen = selected.ae_name or font_info(selected)[1]
        discovered = wanted or chosen
        face = self.registry.installed_postscript(discovered)
        if face and face.ae_name:
            actual = face.ae_name
        else:
            category = "serif" if "serif" in entry.family.lower() else "sans"
            fallback = "SimSun" if category == "serif" else "MicrosoftYaHei"
            actual = next((face.ae_name for name in (chosen, *entry.fallbacks, fallback, "Arial")
                           if (face := self.registry.installed_postscript(name)) and face.ae_name), fallback)
            self.notes.append(f"{layer.id} 未找到已安装的 {discovered or entry.family}，AE 使用 {actual}。")
        if layer.source_positions:
            self.notes.append(f"{layer.id}: native editable text uses line layout. Set aeFallback to bake exact positioned glyphs.")
        ident = layer.fontId + "|" + str(weight) + "|normal"
        self.fonts[ident] = {"css": ident, "ps": actual, "family": entry.family, "cssFamily": entry.family,
                             "weight": weight, "italic": False, "style": "Bold" if weight >= 650 else "Regular",
                             "cjk": any(ord(ch) > 0x2E80 for ch in layer.text),
                             "category": "serif" if "serif" in entry.family.lower() else "sans", "file": entry.file}
        layout = self.shaper.layout(layer)
        # Point text stays editable. Reuse Studio's actual shaped breaks rather
        # than letting AE lay the entire caption out on one unbounded line.
        text = "\n".join(layout.lines) if layer.maxWidth else layer.text
        bounds = layout.bounds
        doc = {"ff": layer.fontId, "fw": weight, "fst": "normal", "fs": layer.fontSize,
               "col": rgba(layer.fill or "#FFFFFF")[:3], "alpha": rgba(layer.fill or "#FFFFFF")[3],
               "ls": layer.letterSpacing / layer.fontSize, "txt": text,
               "tw": bounds[2] - bounds[0], "bounds": list(bounds),
               "justify": layer.align, "leading": layer.lineHeight * layer.fontSize}
        result = {"doc0": doc, "plan": {"mode": "static", "txt": text}}
        if layer.textAnimator:
            text_anim = layer.textAnimator
            # Index non-space characters the same way as TextShaper, including CJK words.
            pattern = r"[A-Za-z0-9_]+|[^\s]" if text_anim.by == "word" else r"[^\s]"
            spans = [len(token) for token in re.findall(pattern, text)]
            if not text_anim.stagger:
                spans = [sum(spans)]
            ranges = []
            index = 0
            for i, length in enumerate(spans):
                start = layer.start + text_anim.start + i * text_anim.stagger
                amount = Keys[float](k=[dict(t=start, v=100, ease=text_anim.ease),
                                        dict(t=start + text_anim.duration, v=0)])
                ranges.append(dict(first=index, last=index + length, amount=track(amount, self.fps)))
                index += length
            result["textAnimator"] = dict(ranges=ranges, offset=[text_anim.initial.x, text_anim.initial.y],
                                          opacity=text_anim.initial.opacity, scale=text_anim.initial.scale,
                                          rotation=text_anim.initial.rotation)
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
        if layer.id in self._bake_ids[comp_cid]:
            if layer.type == "video" and self.project.assets[layer.assetId].cameraSync:
                raise ValueError(f"{layer.id}: camera sync requires native video export")
            # World-space sequences already include ancestor transforms.
            return None if layer.type == "null" else self.bake(layer, comp)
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
        common = {"k": layer.id, "label": layer.name or layer.id, "parent": parent, "blend": layer.blend,
                  "inF": layer.start * self.fps, "outF": (layer.out or comp.duration) * self.fps,
                  "enabled": layer.enabled, "labelColor": self._label_color(layer),
                  **transform_fields(xf, self.fps, layer.glyphScale if layer.type == "text" else (1, 1))}
        if layer.group:
            common["group"] = layer.group
        if layer.type == "null":
            nodes.append(common)
            return None
        self.notes.extend(f"{layer.id}: {hint}" for hint in layer.aeOnlyHints)
        common["masks"] = native_masks(layer.masks)
        if layer.reverseTrim:
            common["reverseTrim"] = layer.reverseTrim
        if layer.timeRemap:
            common["timeRemap"] = track(layer.timeRemap, self.fps)
        # Skia applies the clipped fills before its ordered image-filter chain.
        ordered = sorted(layer.effects, key=lambda e: e.type not in {"tint", "ramp"})
        common["motionEffects"] = [effect_record(effect, self.fps) for effect in ordered]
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
                if self.project.assets[layer.assetId].src.startswith("assets/three/renders/"):
                    common["straightAlpha"] = True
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

    def bake_static_sprite(self, layer: Layer, comp: Composition, comp_cid: str, *, cache_key="",
                           parent_override=None, transform_override=None):
        identity = (self._bake_run, comp_cid, layer.id, "sprite", cache_key)
        digest = hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()[:20]
        directory = self.output / "assets" / ("baked-" + digest)
        directory.mkdir(parents=True, exist_ok=True)
        if self._sprite_renderer is None:
            self._sprite_renderer = Renderer(self.project, self.root)
        png_bytes, (left, top, _, _) = self._sprite_renderer.bake_layer_sprite(
            comp_cid, layer.id, scale=1.0, apply_masks=True, fast_png=True
        )
        (directory / "f_00000.png").write_bytes(png_bytes)
        in_f = layer.start * self.fps
        out_f = (layer.out if layer.out is not None else comp.duration) * self.fps
        xf = transform_override if transform_override is not None else layer.transform
        parent = parent_override if parent_override is not None else layer.parent
        fields = transform_fields(xf, self.fps)
        fields["org"] = (xf.anchor[0] - left, xf.anchor[1] - top)
        self.notes.append(f"{layer.id}: static PNG sprite in {directory.name}.")
        return {"t": "seq", "k": layer.id, "label": layer.name or layer.id,
                "labelColor": self._label_color(layer), "blend": layer.blend,
                "dir": directory.relative_to(self.output).as_posix(),
                "pngs": 1, "seqFps": self.fps, "startF": math.floor(in_f), "inF": in_f, "outF": out_f,
                "parent": parent, "enabled": layer.enabled, **fields}

    def bake(self, layer: Layer, comp: Composition, *, cache_key=""):
        # A layer is only unique inside its composition. A new run must not
        # overwrite a previously published sequence while still exporting.
        cid = next(name for name, item in self.project.compositions.items() if item is comp)
        identity = (self._bake_run, cid, layer.id, cache_key)
        digest = hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()[:20]
        directory = self.output / "assets" / ("baked-" + digest)
        directory.mkdir(parents=True, exist_ok=True)
        # Preserve every parent transform in the isolated rendering.
        parents = set()
        index = {item.id: item for item in comp.layers}
        current = layer.parent
        while current:
            parents.add(current)
            current = index[current].parent
        keep = [item.model_copy(update={"type": "null"}) if item.id in parents
                else item.model_copy(update={"blend": "normal"}) for item in comp.layers
                if item.id == layer.id or item.id in parents]
        baked_comp = comp.model_copy(update={"layers": keep})
        canvas = {"width": comp.width, "height": comp.height}
        meta = self.project.meta.model_copy(update={"renderCanvas": self.project.meta.renderCanvas.model_copy(update=canvas)})
        isolated = self.project.model_copy(update={"compositions": {**self.project.compositions, cid: baked_comp},
                                                  "meta": meta})
        total_frames = frame_count(comp.duration, self.fps)
        in_f = frame_count(layer.start, self.fps)
        out_f = min(total_frames, frame_count(layer.out or comp.duration, self.fps))
        if out_f <= in_f:
            self.notes.append(f"{layer.id}: no visible sample at {self.fps:g} fps.")
            return None
        span = out_f - in_f

        if _layer_is_static_in_comp(layer, comp):
            with Renderer(isolated, self.root) as renderer:
                surface, _ = renderer.render(in_f / self.fps, alpha=True, composition=cid)
                (directory / "f_00000.png").write_bytes(_encode_fast_png(surface))
            if self.layer_progress:
                self.layer_progress(1.0)
            self.notes.append(f"{layer.id}: static PNG fallback (1 frame) in {directory.name}.")
            return {"t": "seq", "k": layer.id, "label": layer.name or layer.id, "labelColor": 11,
                    "blend": layer.blend,
                    "dir": directory.relative_to(self.output).as_posix(),
                    "pngs": 1, "seqFps": self.fps, "startF": in_f, "inF": in_f, "outF": out_f,
                    **transform_fields(Transform(), self.fps)}

        anim_end = _layer_animation_end(layer, comp)
        active_span = min(span, max(1, math.ceil(anim_end * self.fps) - in_f + 1)) if anim_end is not None else span
        if active_span == 1:
            with Renderer(isolated, self.root) as renderer:
                surface, _ = renderer.render(in_f / self.fps, alpha=True, composition=cid)
                (directory / "f_00000.png").write_bytes(_encode_fast_png(surface))
            if self.layer_progress:
                self.layer_progress(1.0)
            self.notes.append(f"{layer.id}: static PNG fallback (1 frame) in {directory.name}.")
            return {"t": "seq", "k": layer.id, "label": layer.name or layer.id, "labelColor": 11,
                    "blend": layer.blend,
                    "dir": directory.relative_to(self.output).as_posix(),
                    "pngs": 1, "seqFps": self.fps, "startF": in_f, "inF": in_f, "outF": out_f,
                    **transform_fields(Transform(), self.fps)}

        # Encode animated fallbacks as a single lossless premultiplied-alpha
        # QuickTime Animation (qtrle) MOV via FFmpeg. Premultiplied readPixels
        # avoids Skia's ~45ms/frame unpremul pass and eliminates hundreds/thousands
        # of slow PNG encodes; held tail frames use native AE Time Remapping.
        directory.rmdir()
        mov_path = self.output / "assets" / ("baked-" + digest + ".mov")
        mov_path.parent.mkdir(parents=True, exist_ok=True)
        width, height = comp.width, comp.height
        rate = Fraction(self.fps).limit_denominator(1000000)
        threads = str(min(12, os.cpu_count() or 4))
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-f", "rawvideo", "-pixel_format", "bgra", "-video_size", f"{width}x{height}",
            "-framerate", str(rate), "-i", "pipe:0",
            "-vf", "format=argb", "-c:v", "qtrle", "-threads:v", threads, str(mov_path),
        ]
        premul_info = skia.ImageInfo.Make(width, height, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType)
        row_bytes = width * 4
        frame_buf = bytearray(row_bytes * height)
        with tempfile.TemporaryFile(dir=mov_path.parent, mode="w+", encoding="utf-8", errors="replace") as log:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
            try:
                with Renderer(isolated, self.root) as renderer:
                    for idx in range(active_span):
                        surface, _ = renderer.render((in_f + idx) / self.fps, alpha=True, composition=cid)
                        if not surface.readPixels(premul_info, frame_buf, row_bytes):
                            raise RuntimeError(f"failed to read premultiplied BGRA for {layer.id}")
                        proc.stdin.write(frame_buf)
                        if self.layer_progress:
                            self.layer_progress((idx + 1) / active_span)
                proc.stdin.close()
                proc.wait(timeout=300)
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                mov_path.unlink(missing_ok=True)
                raise
            if proc.returncode != 0 or not mov_path.is_file() or not mov_path.stat().st_size:
                mov_path.unlink(missing_ok=True)
                log.seek(0)
                raise RuntimeError(f"FFmpeg qtrle bake failed for {layer.id} ({proc.returncode}): {log.read().strip()}")

        entry = {
            "t": "video", "k": layer.id, "label": layer.name or layer.id, "labelColor": 11,
            "blend": layer.blend, "src": mov_path.relative_to(self.output).as_posix(),
            "assetName": mov_path.name, "assetKind": "video",
            "w": width, "h": height, "nw": width, "nh": height,
            "fit": "fill", "opos": ["center", "center"], "r": 0,
            "premulAlpha": True,
            "vstart": in_f / self.fps, "mediaStart": 0, "rate": 1, "loop": False,
            "vdur": (out_f - in_f) / self.fps,
            "sourceFps": self.fps, "sourceDuration": active_span / self.fps,
            "muted": True, "inF": in_f, "outF": out_f,
            **transform_fields(Transform(), self.fps),
        }
        if active_span < span:
            hold_end_t = (active_span - 1) / self.fps
            entry["timeRemap"] = {
                "k": [[in_f, [0.0]], [in_f + active_span - 1, [hold_end_t]]],
                "e": True,
            }
            self.notes.append(
                f"{layer.id}: lossless alpha MOV fallback, {active_span} active / {span} total frames (tail held) in {mov_path.name}."
            )
        else:
            self.notes.append(f"{layer.id}: lossless alpha MOV fallback, {active_span} frames in {mov_path.name}.")
        return entry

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
        resized = (target.width, target.height) != (main.width, main.height)
        wrapped = not self.editable and (flat or resized)
        root = "__motionforge_output" if wrapped else "main"
        while wrapped and root in self.project.compositions:
            root += "_"
        try:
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
                width, height = comp.width, comp.height
                if self.editable and resized and cid == root:
                    # One hidden parent gives all top-level layers the same canvas
                    # mapping without grouping the timeline into a single plate.
                    width, height = target.width, target.height
                    factor = min(width / main.width, height / main.height)
                    fit = Transform(x=(width - main.width * factor) / 2, y=(height - main.height * factor) / 2,
                                    scale=(factor * 100, factor * 100))
                    key = "__motionforge_canvas"
                    taken = {item["k"] for item in layers + nodes}
                    while key in taken:
                        key += "_"
                    for item in layers + nodes:
                        if not item.get("parent"):
                            item["parent"] = key
                    nodes.append({"k": key, "label": "画布缩放", "shy": True, "labelColor": 6,
                                  **transform_fields(fit, self.fps)})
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
                                     "w": width, "h": height, "frames": frame_count(comp.duration, self.fps),
                                     "bg": bg if cid == root else "rgba(0,0,0,0)"})
                done += 1
                if progress:
                    progress(done, total)
        finally:
            if self._sprite_renderer is not None:
                self._sprite_renderer.close()
                self._sprite_renderer = None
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
                self.layer_progress = (lambda fraction, done=done: progress(done + fraction, total)) if progress else None
                media = self.copied(entry.assetId)
                self.layer_progress = None
                audio.append({"cid": root, "id": entry.id, "file": media.get("originalSrc", media["src"]),
                              "assetName": media["assetName"],
                              "label": entry.id, "labelColor": 9, "precomp": "SFX" if entry.group == "SFX" else None,
                              **entry.model_dump(), "vol": 10 ** (entry.gainDb / 20)})
            done += 1
            if progress:
                progress(done, total)
        project_title = re.sub(r"[\\/]+", " ", self.project.meta.title or "MotionForge").strip() or "MotionForge"
        manifest = {"project": project_title, "root": root, "fps": self.fps, "comps": comp_records,
                    "duration": self.project.meta.duration, "fonts": list(self.fonts.values()), "audio": audio,
                    "width": target.width, "height": target.height}
        if self.camera_sync:
            manifest["cameraSync"] = 1
        atomic_json(self.output / "manifest.json", manifest, ascii_only=True)
        atomic_text(self.output / "export_report.txt", "\n".join(dict.fromkeys(self.notes)) + "\n" if self.notes else "Native export\n")
        if progress:
            progress(total, total)
        return manifest


def mapped(spec, fn):
    if "v" in spec:
        return {"v": [fn(spec["v"][0])]}
    return {**spec, "k": [[row[0], [fn(row[1][0])], *row[2:]] for row in spec["k"]]}
