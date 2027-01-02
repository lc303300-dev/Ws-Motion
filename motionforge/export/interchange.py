"""Map the same visible layer instances and clocks to both editing formats."""

import math
from bisect import bisect_left
from dataclasses import dataclass, replace
from pathlib import Path

import av

from motionforge.core.animation import components, tracks
from motionforge.core.cut_color import original
from motionforge.core.easing import value_at
from motionforge.core.media_video import stream_duration, video_details
from motionforge.core.timeline import IDENTITY, layer_matrix, point
from motionforge.core.timebase import frame_count
from motionforge.export.cadence import align_24
from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.interview import captions
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Audio, Layer, Transform, resolve_asset


@dataclass(frozen=True)
class Instance:
    composition: str
    layer: Layer
    path: str
    origin: float
    start: float
    end: float
    ancestors: tuple[tuple[str, Layer], ...] = ()

    @property
    def source_in(self):
        l = self.layer
        return l.mediaStart + (self.start - self.origin - l.start + l.reverseTrim) * l.playbackRate

    def on_timeline(self):
        return self.layer.model_copy(update=dict(id=self.path, start=self.start, out=self.end,
                                                  mediaStart=max(0, self.source_in), reverseTrim=0))


def instances(project):
    """Expand simple nested sequences per occurrence. Keep composite operations isolated."""
    def visit(cid, prefix, origin, start, stop, ancestors):
        comp = project.compositions[cid]
        for layer in comp.layers:
            if not layer.enabled or layer.type == "null":
                continue
            a = max(start, origin + layer.start)
            b = min(stop, origin + min(comp.duration, layer.out or comp.duration))
            if a >= b - 1e-9:
                continue
            name = prefix + layer.id
            if layer.type == "precomp":
                child = project.compositions[layer.compId]
                offset = origin + layer.start - layer.mediaStart
                if (not layer.loop and not layer.timeRemap and not layer.reverseTrim and layer.playbackRate == 1
                        and not layer.parent and not layer.masks and not layer.effects and layer.blend == "normal"
                        and layer.transform == Transform() and (layer.baseMatrix or IDENTITY) == IDENTITY
                        and child.width == comp.width and child.height == comp.height
                        and (layer.collapse or all(not l.enabled or l.blend == "normal" for l in child.layers))
                        and (not layer.mediaStart or offset + child.duration >= b - 1e-9)):
                    yield from visit(layer.compId, name + "/", offset, a, b, (*ancestors, (cid, layer)))
                    continue
            yield Instance(cid, layer, name, origin, a, b, ancestors)

    return visit("main", "", 0., 0., project.meta.duration, ())


def is_caption(layer):
    return captions(layer) or (layer.type == "text" and (layer.group or "").split("/")[-1] in {"旁白字幕", "字幕"})


def audio_spans(project, root):
    """A short source ends in silence in Studio. Link just its audible span."""
    lengths = {}
    for track in project.audio.tracks:
        stop = min(project.meta.duration, track.start + track.dur)
        if not track.enabled or stop <= track.start:
            continue
        src = project.assets[track.assetId].src
        if src not in lengths:
            with av.open(str(resolve_asset(root, src))) as media:
                if not media.streams.audio:
                    raise ValueError(f"音轨 {track.id} 引用的文件没有声音")
                lengths[src] = stream_duration(media, media.streams.audio[0])
        if lengths[src] > 0:
            stop = min(stop, track.start + lengths[src] - track.mediaStart)
        if stop > track.start + 1e-6:
            yield track, stop


def gain_envelope(track, length, fps):
    """Gain in linear units at fade corners and each frame of an overlap."""
    if track.gainEnvelope or track.duckEnvelope:
        from .audio_mix import gain_at
        # Native exchange formats interpolate amplitudes, not decibels. Sample
        # changing spans at the delivery frame grid, retaining exact corners.
        edges = {0., length}
        for point in (*track.gainEnvelope, *track.duckEnvelope):
            if 0 < point.t < length:
                edges.add(point.t)
        for t in (track.fadeIn, track.dur - track.fadeOut):
            if 0 < t < length:
                edges.add(t)
        last = 0.
        yield 0., gain_at(track, 0.)
        for stop in sorted(edges - {0.}):
            a, b = gain_at(track, last), gain_at(track, stop)
            if a != b or gain_at(track,(last+stop)/2) != a:
                for i in range(math.floor(last*fps)+1,math.ceil(stop*fps)):
                    if last < i/fps < stop:
                        yield i/fps, gain_at(track,i/fps)
            yield stop,b
            last = stop
        return
    gain = 10**(track.gainDb/20)
    edges = {0., length}
    if track.fadeIn:
        edges.add(min(length, track.fadeIn))
    if track.fadeOut:
        edges.add(min(length, track.dur - track.fadeOut))
    if track.fadeIn + track.fadeOut > track.dur:
        edges.update(i/fps for i in range(math.ceil((track.dur - track.fadeOut) * fps),
                                         math.ceil(min(length, track.fadeIn) * fps)))
    for t in sorted(edges):
        value = gain
        if track.fadeIn:
            value *= min(1., t / track.fadeIn)
        if track.fadeOut:
            value *= min(1., max(0., (track.dur - t) / track.fadeOut))
        yield t, value


def _needs_movie(layer):
    # Only use an intermediate for content that changes inside the layer, or
    # geometry that cannot be expressed with the destination's motion controls.
    if (layer.type == "precomp" or layer.parent or layer.baseMatrix or layer.transform.skew != 0
            or layer.textAnimator or layer.shimmer):
        return True
    if layer.type == "video":
        return bool(layer.loop or layer.timeRemap or layer.playbackRate <= 0 or layer.masks or layer.effects)
    return any(any(tracks(obj)) for obj in components(layer) if obj is not layer.transform)


def _movie(project, root, use, output, cancel):
    """Isolate an occurrence without changing its parents, LUT scope or local clocks."""
    comps = dict(project.compositions)
    for cid, selected in (*use.ancestors, (use.composition, use.layer)):
        comp = comps[cid]
        layers = [l.model_copy(update={"enabled": l is selected, "excludeFromAlpha": False, "blend": "normal"})
                  for l in comp.layers]
        comps[cid] = comp.model_copy(update={"layers": layers})
    part = project.model_copy(update=dict(compositions=comps, audio=Audio(), story=[], drama=[], scenes3d={}))
    fps = part.meta.fps
    render_project(part, root, output, check_cancel=cancel,
                   frame_range=(frame_count(use.start, fps), frame_count(use.end, fps)))


@dataclass(frozen=True)
class Visual:
    use: Instance
    file: Path
    kind: str  # source, graphic or isolated
    bounds: tuple | None = None
    original: Path | None = None  # Unmodified file behind a clock-aligned copy.

    def poses(self, project, width, height):
        """Sample at timeline frames, preserving eased paths and moving anchors."""
        design, canvas = project.meta.designCanvas, project.meta.renderCanvas
        l = self.use.layer
        if self.kind == "isolated":
            return [(0., (1., 1., 0., 0., 0., 1.))]
        scale = min(canvas.width / design.width, canvas.height / design.height)
        if self.bounds is not None:
            left, top, right, bottom = self.bounds
            cx, cy = (left + right) / 2, (top + bottom) / 2
            sx, sy = (right - left) / width, (bottom - top) / height
        else:
            fit = l.fit or "cover"
            w = l.width or (width if fit == "native" else design.width)
            h = l.height or (height if fit == "native" else design.height)
            cx, cy = w / 2, h / 2
            sx, sy = w / width, h / height
            if fit in {"cover", "contain"}:
                sx = sy = (max if fit == "cover" else min)(sx, sy)
        times = [0.]
        if any(tracks(l.transform)):
            fps = project.meta.fps
            duration = self.use.end - self.use.start
            times.extend(i / fps for i in range(1, frame_count(duration, fps)))
            times.append(duration)
        result = []
        for elapsed in times:
            t = self.use.start - self.use.origin + elapsed
            x, y = point(layer_matrix(l, t), cx, cy)
            kx, ky = value_at(l.transform.scale, t)
            pos = (scale * sx * kx / 100, scale * sy * ky / 100,
                   (x - design.width / 2) * scale / canvas.width,
                   (y - design.height / 2) * scale / canvas.height,
                   value_at(l.transform.rotation, t), max(0, min(1, value_at(l.transform.opacity, t) / 100)))
            result.append((elapsed, pos))
        return result


def keyframes(poses, column):
    """Return only changing parameters and discard redundant linear samples."""
    values = [(t, p[column]) for t, p in poses]
    if all(math.isclose(v, values[0][1], abs_tol=1e-9) for _, v in values):
        return []
    result = []
    for t, v in values:
        if len(result) >= 2:
            (a, x), (b, y) = result[-2:]
            if abs(x + (v - x) * (b - a) / (t - a) - y) <= 1e-8:
                result.pop()
        result.append((t, v))
    return result


def _place(lanes, clip):
    use = clip.use
    slot = len(lanes)
    index = 0
    while slot:
        row = lanes[slot - 1]
        i = bisect_left(row, use.start, key=lambda c: c.use.start)
        if ((i and row[i-1].use.end > use.start + 1e-9) or
                (i < len(row) and row[i].use.start < use.end - 1e-9)):
            break
        slot -= 1
        index = i
    if slot == len(lanes):
        lanes.append([])
    lanes[slot].insert(index, clip)


def _needs_raster_transform(use, project, size, premiere):
    """Check only transforms that cannot be represented in the target format."""
    layer, fps = use.layer, project.meta.fps
    design, canvas = project.meta.designCanvas, project.meta.renderCanvas
    tr = layer.transform
    crop = False
    kx = ky = 1.
    if size:
        fit = layer.fit or "cover"
        w = layer.width or (size[0] if fit == "native" else design.width)
        h = layer.height or (size[1] if fit == "native" else design.height)
        if fit in {"native", "stretch"}:
            kx, ky = w / size[0], h / size[1]
        crop = fit == "cover" and not math.isclose(w * size[1], h * size[0])
    if crop:
        # Both editors scale the entire source. A centred crop is equivalent
        # only while the cropped box covers every corner of the output frame.
        scale = min(canvas.width / design.width, canvas.height / design.height)
        dx, dy = canvas.width / scale / 2, canvas.height / scale / 2
        corners = [(design.width / 2 + x, design.height / 2 + y)
                   for x in (-dx, dx) for y in (-dy, dy)]
    t0 = use.start - use.origin
    animated = (crop and any(tracks(tr))) or hasattr(tr.scale, "k")
    count = frame_count(use.end - use.start, fps) if animated else 1
    sx0, sy0 = value_at(tr.scale, t0)
    for i in range(count):
        t = t0 + i / fps
        sx, sy = value_at(tr.scale, t)
        if premiere:
            if sx < 0 or sy < 0 or not math.isclose(sx*kx, sy*ky, abs_tol=1e-8):
                return True
        elif (sx < 0) != (sx0 < 0) or (sy < 0) != (sy0 < 0):
            return True
        if crop:
            a, b, c, d, x, y = layer_matrix(layer, t)
            det = a*d - b*c
            if abs(det) < 1e-10:
                return True
            for px, py in corners:
                u, v = px - x, py - y
                if not (-1e-6 <= (d*u-c*v)/det <= w+1e-6 and -1e-6 <= (a*v-b*u)/det <= h+1e-6):
                    return True
    return False


def _hold_start(use, seconds, fps):
    """Keep all full linked frames, then freeze the tail instead of overrunning the source."""
    if seconds is None:
        return use.end
    speed = use.layer.playbackRate
    if use.source_in + (use.end - use.start) * speed <= seconds + .001:
        return use.end
    limit = use.start + (seconds - use.source_in) / speed
    return max(use.start, math.floor(limit * fps + 1e-7) / fps)


def aligned_sources(clips):
    """Report each lossless clock conversion once even for repeated or split shots."""
    return list({clip.file: dict(assetId=clip.use.layer.assetId, original=clip.original.name,
                                 file=clip.file.name, fps=24)
                 for clip in clips if clip.original}.values())


def prepare(project, root, directory, cancel, *, premiere=False):
    """Preserve stacking order across cuts and overlapping video/graphics lanes."""
    from .compatibility import require_editable
    require_editable(project, "premiere" if premiere else "jianying")
    lanes, lines = [], []
    sources, aligned = {}, {}
    fps = project.meta.fps
    boundaries = sorted({frame_count(t, fps) / fps for fx in project.adjustments
                         if fx.enabled and fx.kind == "lut" and fx.amount for t in (fx.start, fx.end)})
    with Renderer(project, root) as renderer:
        for index, use in enumerate(instances(project)):
            cancel()
            layer = use.layer
            if frame_count(use.end, fps) <= frame_count(use.start, fps):
                continue
            if is_caption(layer):
                lines.append(use)
                continue
            # Both the isolated render and linked motion keys must sample the same
            # frames as Studio, even when cuts fall between two timeline frames.
            use = replace(use, start=frame_count(use.start, fps) / fps, end=frame_count(use.end, fps) / fps)
            video = layer.type == "video"
            isolate = _needs_movie(layer) or (video and use.source_in < -1e-7)
            hold = use.end
            size = None
            if video and not isolate:
                if layer.assetId not in sources:
                    path = original(root, project.assets[layer.assetId])
                    sources[layer.assetId] = path, *video_details(path)
                source, size, seconds, _, phase = sources[layer.assetId]
                hold = _hold_start(use, seconds, fps)
            if isolate or _needs_raster_transform(use, project, size, premiere):
                path = directory / f"overlay-{index:04}.mov"
                _movie(project, root, use, path, cancel)
                _place(lanes, Visual(use, path, "isolated"))
                continue
            # Static graphics and held frames need one still per distinct look.
            # Linked Premiere sources keep their LUT changes in the sidecar.
            cuts = set()
            if use.start < hold < use.end:
                cuts.add(hold)
            if use.composition == "main" and (video or layer.id in renderer.lut_cards
                                               or layer.type == "image" and renderer.still_lut):
                cuts.update(t for t in boundaries if use.start < t < use.end and
                            (not premiere or not video or t > hold))
            edges = [use.start, *sorted(cuts), use.end]
            for n, (a, b) in enumerate(zip(edges, edges[1:]), 1):
                cancel()
                if frame_count(b, fps) <= frame_count(a, fps):
                    continue
                name = f"{use.path}#{n}" if cuts else use.path
                piece = replace(use, start=a, end=b, path=name)
                if video and a < hold:
                    if phase and source not in aligned:
                        aligned[source] = align_24(source, directory / f"source-{index:04}-24fps.mp4", cancel)
                    clip = Visual(piece, aligned.get(source, source), "source", original=source if phase else None)
                else:
                    path = directory / f"graphic-{index:04}-{n}.png"
                    data, bounds = renderer.bake_layer_sprite(use.composition, layer.id, at=a-use.origin,
                                                              apply_masks=True)
                    path.write_bytes(data)
                    clip = Visual(piece, path, "graphic", bounds)
                _place(lanes, clip)
    return lanes, sorted(lines, key=lambda c: c.start)
