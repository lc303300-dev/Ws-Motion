"""Frame-exact 2D exposure and transition constraints shared by edits and Skia."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math

from motionforge.core.timebase import CUT_EPSILON


@dataclass(frozen=True, slots=True)
class TransitionWindow:
    left: str
    right: str
    start: int
    cut: int
    end: int
    kind: str


def has_temporal(project):
    return any(layer.transitionOut or (layer.enabled and layer.shutter and layer.shutter.active)
               for layer in project.compositions["main"].layers)


def _capacity(layer, limit, fps, duration, *, outgoing):
    """Timeline and source handles, in complete sequence frames at the edit rate."""
    stop = layer.out or limit
    if stop > limit + CUT_EPSILON:
        raise ValueError(f"{layer.id}: 转场镜头超出序列")
    span = stop - layer.start
    room = limit
    if layer.type == "video":
        if not duration or not math.isfinite(duration):
            raise ValueError(f"{layer.id}: 缺少可核验的视频时长，不能计算转场余量")
        tail = duration - layer.mediaStart - span * layer.playbackRate
        if tail < -1e-7:
            raise ValueError(f"{layer.id}: 镜头本身超过视频时长，原片余量不足")
        room = (tail if outgoing else layer.mediaStart) / layer.playbackRate
    return math.floor(span * fps + 1e-6), math.floor(min(limit, room) * fps + 1e-6)


def check_decoded_handle(layer, window, fps, limit, duration):
    """A shorter replacement or proxy must not turn a handle into a held last frame."""
    outgoing = layer.id == window.left
    _, room = _capacity(layer, limit, fps, duration, outgoing=outgoing)
    needed = window.end - window.cut if outgoing else window.cut - window.start
    if room < needed:
        raise ValueError(f"{layer.id}: 实际视频的转场余量不足，需要 {needed} 帧，只有 {room} 帧")


def transition_windows(project, *, durations=None):
    """Sorted half-open windows. A still has no media clock or finite source handles."""
    main = project.compositions["main"]
    outgoing = [layer for layer in main.layers if layer.transitionOut]
    if not outgoing:
        return ()
    fps, limit = project.meta.fps, main.duration
    if abs(limit - project.meta.duration) > CUT_EPSILON:
        raise ValueError("转场需要主合成和序列时长一致")
    positions = {layer.id: i for i, layer in enumerate(main.layers)}

    def duration(layer):
        if durations is not None and layer.assetId in durations:
            return durations[layer.assetId]
        return project.assets[layer.assetId].duration

    windows = []
    for left in outgoing:
        spec = left.transitionOut
        if spec.to not in positions or spec.to == left.id:
            raise ValueError(f"{left.id}: 转场目标 {spec.to} 不存在或指向自身")
        right = main.layers[positions[spec.to]]
        if not left.enabled and not right.enabled:
            continue  # An export snapshot can explicitly hide both inputs.
        for layer in (left, right):
            if not layer.enabled or layer.type not in {"image", "video"}:
                raise ValueError(f"{layer.id}: 转场需要两个启用的图片或视频镜头")
            if (layer.blend != "normal" or layer.parent or layer.effects or layer.finishMix
                    or layer.loop or layer.timeRemap or layer.playbackRate <= 0
                    or layer.shutter and layer.shutter.active):
                raise ValueError(f"{layer.id}: 转场仅支持无父级、无特效、无快门、普通混合的正向恒速镜头")
        cut = round(right.start * fps)
        if (left.out is None or abs(left.out - right.start) > CUT_EPSILON or abs(left.out - cut / fps) > CUT_EPSILON
                or abs(right.start - cut / fps) > CUT_EPSILON):
            raise ValueError(f"{left.id} → {right.id}: 转场需要首尾相邻且切点对齐整帧")
        left_span, tail = _capacity(left, limit, fps, duration(left), outgoing=True)
        right_span, head = _capacity(right, limit, fps, duration(right), outgoing=False)
        # floor(n / 2) frames precede the cut, ceil(n / 2) frames follow it.
        maximum = min(2 * min(left_span, head) + 1, 2 * min(right_span, tail))
        if spec.frames > maximum:
            raise ValueError(f"{left.id} → {right.id}: 镜头长度或原片余量不足，最多可做 "
                             f"{maximum if maximum >= 3 else 0} 帧转场")
        start = cut - spec.frames // 2
        end = start + spec.frames
        windows.append(TransitionWindow(left.id, right.id, start, cut, end, spec.kind))
    windows.sort(key=lambda window: window.start)
    if any(a.end > b.start for a, b in zip(windows, windows[1:])):
        raise ValueError("相邻转场区间不能重叠")

    # A sequence can contain thousands of cuts. Check only windows that actually
    # intersect each layer instead of scanning the entire stack once per cut.
    starts = [w.start / fps for w in windows]
    ends = [w.end / fps for w in windows]

    def intersecting(a, b):
        return range(bisect_right(ends, a + CUT_EPSILON), bisect_left(starts, b - CUT_EPSILON))

    for index, other in enumerate(main.layers):
        if not other.enabled or other.type == "null":
            continue
        for j in intersecting(other.start, other.out or limit):
            window = windows[j]
            if other.id in (window.left, window.right):
                continue
            low, high = sorted((positions[window.left], positions[window.right]))
            if low < index < high or other.type == "video" or other.blend != "normal":
                raise ValueError(f"{other.id}: 转场区间有夹层、视频重叠或非普通混合")
    if any(e.enabled and e.kind == "neural" and intersecting(e.start, e.end) for e in project.adjustments):
        raise ValueError("转场不能与神经精修区间重叠")
    return tuple(windows)


def validate_temporal(project):
    main = project.compositions["main"]
    for cid, comp in project.compositions.items():
        if cid != "main" and any(l.transitionOut or (l.shutter and l.shutter.active) for l in comp.layers):
            raise ValueError(f"{cid}: 局部快门与转场只支持主合成")
    if not has_temporal(project):
        return
    windows = transition_windows(project)
    blends = [l for l in main.layers if l.enabled and l.blend != "normal"]
    collapsed = [l for l in main.layers if l.enabled and l.type == "precomp" and l.collapse]
    if collapsed:
        from motionforge.core.render_plan import blended_comps
        blended = blended_comps(project)
        blends.extend(l for l in collapsed if l.compId in blended)
    if blends:
        fps = project.meta.fps
        if any(l.start < w.end / fps and w.start / fps < (l.out or main.duration)
               for l in blends for w in windows):
            raise ValueError("转场不能与跨层遮罩或非普通混合重叠")
        for layer in main.layers:
            if layer.enabled and layer.shutter and layer.shutter.active:
                if any(other.start < (layer.out or main.duration) and layer.start < (other.out or main.duration)
                       for other in blends):
                    raise ValueError(f"{layer.id}: 局部快门不能与跨层遮罩或非普通混合重叠")
