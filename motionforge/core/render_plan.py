"""Timeline properties shared by Studio prefetch and movie rendering."""

from .timebase import frame_count
from motionforge.schema.temporal import transition_windows


def blended_comps(project):
    """Propagate blends through collapsed parents once, even for shared precomps."""
    parents, blended = {}, set()
    for cid, comp in project.compositions.items():
        for layer in comp.layers:
            if layer.enabled and layer.blend != "normal":
                blended.add(cid)
            if layer.enabled and layer.collapse:
                parents.setdefault(layer.compId, set()).add(cid)
    queue = list(blended)
    while queue:
        for parent in parents.get(queue.pop(), ()):
            if parent not in blended:
                blended.add(parent)
                queue.append(parent)
    return blended


def static_layer_count(comp):
    """Bottom layers Skia can composite once and reuse across the entire clock."""
    from .animation import curves

    parents = set()
    for index, layer in enumerate(comp.layers):
        if (layer.blend == "dancing-dissolve" or layer.type in {"video", "precomp"}
                or layer.shutter and layer.shutter.active or layer.transitionOut
                or layer.textAnimator or next(curves(layer), None) is not None
                or layer.start != 0 or (layer.out or comp.duration) < comp.duration
                or layer.parent is not None and layer.parent not in parents):
            return index
        parents.add(layer.id)
    return len(comp.layers)


def overlaps(start, end, fps, frame_range):
    """Does a main-timeline effect or layer contribute any sampled frames?"""
    return frame_range is None or (frame_count(end, fps) > frame_range[0]
                                   and frame_count(start, fps) < frame_range[1])


def transition_ranges(project):
    """Extended read envelopes of both sources, including chained transitions."""
    spans = {}
    for window in transition_windows(project):
        for key in (window.left, window.right):
            spans[key] = (spans[key][0] if key in spans else window.start, window.end)
    return spans


def active_layers(project, frame_range=None):
    """Keep all children of active precomps. Their clocks can loop or reverse."""
    seen = set()
    extended = transition_ranges(project) if frame_range is not None else {}

    def visit(cid):
        if cid in seen:
            return
        seen.add(cid)
        comp = project.compositions[cid]
        for layer in comp.layers:
            if not layer.enabled or layer.start >= comp.duration:
                continue
            if cid == "main" and not overlaps(layer.start, layer.out or comp.duration, project.meta.fps, frame_range):
                span = extended.get(layer.id)
                if not span or span[0] >= frame_range[1] or span[1] <= frame_range[0]:
                    continue
            yield layer
            if layer.type == "precomp":
                yield from visit(layer.compId)

    return visit("main")


def audio_tracks(audio, start, end):
    """Audio is trimmed on the sample clock, independently of video sampling."""
    return (track for track in audio.tracks
            if track.enabled and track.start < end and track.start + track.dur > start)


def timeline_assets(project, frame_range=None, *, include_audio=True):
    """Keep the media library intact but prepare only assets used by playback."""
    ids = {}
    for layer in active_layers(project, frame_range):
        if layer.assetId:
            ids[layer.assetId] = None
        if layer.sourceInk:
            ids[layer.sourceInk.assetId] = None
    if include_audio:
        start, end = (0, project.meta.duration) if frame_range is None else (
            frame_range[0] / project.meta.fps, frame_range[1] / project.meta.fps)
        for track in audio_tracks(project.audio, start, end):
            ids[track.assetId] = None
    return {key: project.assets[key] for key in ids}


def timeline_look_files(project, assets, frame_range=None):
    """Project-relative LUTs and bundled fonts read by the visible timeline."""
    paths = {asset.inputLut for asset in assets.values() if asset.inputLut}
    paths.update(fx.lut for fx in project.adjustments if fx.kind == "lut" and fx.enabled and fx.amount and fx.lut
                 and overlaps(fx.start, fx.end, project.meta.fps, frame_range))
    for layer in active_layers(project,frame_range):
        if layer.grade and layer.grade.enabled and layer.grade.inputLut:
            paths.add(layer.grade.inputLut)
        if layer.type == "text" and (font := project.fonts.get(layer.fontId)):
            paths.update(src for src in (font.file, font.subsetFile) if src)
    return sorted(paths)


def needs_sequential_decode(project, proxies, start, stop):
    """Independent chunks of the same camera shot would re-decode each GOP.

    Keep intra-frame proxies and motion graphics parallel. For nested timelines
    the child's clock may be retimed, so check the active parent's full contents.
    """
    seen = set()
    extended = transition_ranges(project)

    def needs_decoder(cid):
        if cid in seen:
            return False
        seen.add(cid)
        comp = project.compositions[cid]
        for layer in comp.layers:
            if not layer.enabled or layer.start >= comp.duration:
                continue
            if cid == "main" and (layer.start >= stop or (layer.out or comp.duration) <= start):
                span = extended.get(layer.id)
                if not span or span[0] >= stop * project.meta.fps or span[1] <= start * project.meta.fps:
                    continue
            if layer.type == "video" and layer.assetId not in proxies:
                return True
            if layer.type == "precomp" and needs_decoder(layer.compId):
                return True
        return False

    return needs_decoder("main")


def continuous_plate(project):
    """One uninterrupted video and at most one simple overlay at a time."""
    layers = [layer for layer in project.compositions["main"].layers if layer.enabled]
    duration = project.meta.duration
    if (not layers or layers[0].type != "video" or layers[0].start > 0 or (layers[0].out or duration) < duration
            or layers[0].effects or layers[0].masks or layers[0].timeRemap or layers[0].playbackRate != 1):
        return False
    overlays = sorted(layers[1:], key=lambda layer: layer.start)
    return (all(layer.type == "image" and layer.blend == "normal" and not any(e.tracks for e in layer.effects)
                and not layer.masks for layer in overlays)
            and all((a.out or duration) <= b.start for a, b in zip(overlays, overlays[1:])))


def per_frame_filters(project):
    """These filters cannot use a static image sprite and can dominate the render."""
    return any(layer.enabled and layer.effects and (
        layer.type != "image" or layer.masks or any(effect.tracks for effect in layer.effects)
    ) for comp in project.compositions.values() for layer in comp.layers)


def video_cuts(project):
    """At least two successive base shots, rather than simultaneous plates."""
    duration = project.meta.duration
    earliest_end, latest_start = duration, 0.
    for layer in project.compositions["main"].layers:
        if layer.enabled and layer.type == "video" and layer.start < duration:
            earliest_end = min(earliest_end, layer.out or duration)
            latest_start = max(latest_start, layer.start)
            if earliest_end <= latest_start:
                return True
    return False
