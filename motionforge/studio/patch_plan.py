"""Prove which intervals can keep the last Studio render's closed H.264 groups."""

from dataclasses import dataclass
from hashlib import sha256

from motionforge.core.cut_color import solid_cards, still_lane
from motionforge.core.encoding import seek_interval
from motionforge.core.render_plan import blended_comps, static_layer_count, transition_ranges
from motionforge.core.timebase import frame_count


@dataclass(frozen=True)
class PicturePlan:
    fixed: tuple
    layers: tuple
    frames: int
    group: int

    def changes(self, previous):
        """Conservative envelope covering both old and new placements, rounded out to IDRs."""
        if previous is None or self.fixed != previous.fixed:
            return None
        start, end = self.frames, 0
        for old, new in zip(previous.layers, self.layers, strict=True):
            if old != new:
                start = min(start, old[0], new[0])
                end = max(end, old[1], new[1])
        if start >= end:
            return None
        start = max(0, start // self.group * self.group)
        end = min(self.frames, (end + self.group - 1) // self.group * self.group)
        # Allow for a second MP4 pass and process startup. On widespread
        # changes the ordinary single encode is faster and uses less disk.
        if 0 < end - start <= self.frames // 2:
            return start, end


def picture_plan(project, picture):
    """Only whole, long movies qualify. Cache small digests, never live project models."""
    fps = project.meta.fps
    frames = frame_count(project.meta.duration, fps)
    group = seek_interval(fps)
    main = project.compositions["main"]
    if picture.span != (0, frames) or frames < max(240, group * 16):
        return None

    # Fix all frame-global inputs, including Skia's static prefix, colour targets,
    # compositing order and parent transforms (which can affect a child outside
    # the parent's own visible interval).
    global_spec = project.model_dump_json(by_alias=True, exclude={
        "assets", "compositions", "audio", "drama", "story"})
    parents = {layer.parent for layer in main.layers if layer.parent}
    fixed = (sha256(global_spec.encode()).digest(), picture.bitrate, picture.faces,
             {k: (p, picture.files[p]) for k, p in picture.looks.items()},
             main.model_dump_json(exclude={"layers"}), static_layer_count(main), blended_comps(project),
             still_lane(project), solid_cards(project) if project.adjustments else None,
             tuple((l.id, l.type, l.enabled, l.blend, l.collapse, l.parent) for l in main.layers),
             tuple(l.model_dump_json() for l in main.layers if l.id in parents))

    # Any changed source in a nested composition invalidates every main
    # placement of that composition, even when retimed, looped or reversed.
    assets, children = {}, {}
    for key, path in picture.media.items():
        stamp = sha256(project.assets[key].model_dump_json().encode())
        stamp.update(str(path).encode())
        stamp.update(picture.files[path].encode())
        assets[key] = stamp.digest()

    def signature(layer):
        stamp = sha256(layer.model_dump_json(by_alias=True).encode())
        if layer.assetId in assets:
            stamp.update(assets[layer.assetId])
        if layer.sourceInk and layer.sourceInk.assetId in assets:
            stamp.update(assets[layer.sourceInk.assetId])
        if layer.type == "precomp" and layer.enabled:
            key = layer.compId
            if key not in children:
                child = project.compositions[key]
                value = sha256(child.model_dump_json(exclude={"layers"}).encode())
                for row in child.layers:
                    value.update(signature(row))
                children[key] = value.digest()
            stamp.update(children[key])
        return stamp.digest()

    extended = transition_ranges(project)
    # A hard cut may truncate a neighbouring layer's exposure by up to one frame.
    margin = int(any(l.enabled and l.shutter and l.shutter.active for l in main.layers))

    def span(layer):
        start = frame_count(layer.start, fps)
        end = frame_count(layer.out or main.duration, fps)
        a, b = extended.get(layer.id, (start, end))
        return max(0, min(a, start) - margin), min(frames, max(b, end) + margin), signature(layer)

    layers = tuple(span(layer) for layer in main.layers if layer.enabled)
    return PicturePlan(fixed, layers, frames, group)
