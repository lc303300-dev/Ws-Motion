"""Resolve inclusive project frame numbers onto the export's absolute sampling clock."""

from motionforge.core.timebase import frame_count

MOVIE_OPTIONS = ("firstFrame", "lastFrame", "mute", "hideText", "hiddenLayers", "bgmVariants", "resumeMiB")


def export_canvas(project, resolution, fps=None):
    """Override output sampling only on the export snapshot, keeping timeline times in seconds."""
    changes = {}
    if fps is not None:
        if not 1 <= fps <= 240:
            raise ValueError("输出帧率需在 1 到 240 之间。")
        changes["fps"] = {23.976: 24000/1001, 29.97: 30000/1001, 59.94: 60000/1001}.get(fps, fps)
        if abs(changes["fps"]-project.meta.fps) > 1e-7 and any(
                layer.transitionOut for layer in project.compositions["main"].layers):
            raise ValueError("定帧转场需要保持工程帧率，请先重新试算转场")
    if resolution != "native":
        from motionforge.schema.project import Canvas
        base = project.meta.designCanvas
        scale = int(resolution) / min(base.width, base.height)
        changes["renderCanvas"] = Canvas(width=max(2, round(base.width * scale / 2) * 2),
                                         height=max(2, round(base.height * scale / 2) * 2))
    if not changes:
        return project
    return project.model_copy(update={"meta": project.meta.model_copy(update=changes)})


def resolve_range(meta, first=None, last=None, *, fps=None):
    if first is None and last is None:
        return None
    total = frame_count(meta.duration, meta.fps)
    if type(first) is not int or type(last) is not int or not 0 <= first <= last < total:
        raise ValueError(f"请填写 0 到 {total - 1} 之间的首帧和末帧，包含两端。")
    rate = fps or meta.fps
    start = frame_count(first / meta.fps, rate)
    stop = frame_count(min((last + 1) / meta.fps, meta.duration), rate)
    if stop <= start:
        raise ValueError("此范围在所选输出帧率下没有画面，请扩大范围或跟随项目帧率。")
    return start, stop


def mute(project):
    """No edits or changes to the source timeline, including its individual track switches."""
    return project.model_copy(update={"audio": project.audio.model_copy(update={"tracks": []})})


def hide_layers(project, hidden=None, *, text=False):
    """Hide artwork in a movie snapshot, retaining IDs, nesting and parent transforms."""
    hidden = hidden or {}
    if not text and not hidden:
        return project
    if hidden.keys() - project.compositions.keys():
        raise ValueError("待隐藏的合成不存在，请核对合成 ID。")
    changes = {}
    for cid, comp in project.compositions.items():
        ids = set(hidden.get(cid, ()))
        if ids and ids - {layer.id for layer in comp.layers}:
            raise ValueError(f"合成「{cid}」中待隐藏的图层不存在，请核对图层 ID。")
        if text:
            ids.update(layer.id for layer in comp.layers if layer.type == "text")
        if ids:
            layers = [layer.model_copy(update={"enabled": False}) if layer.id in ids and layer.enabled
                      else layer for layer in comp.layers]
            changes[cid] = comp.model_copy(update={"layers": layers})
    if not changes:
        return project
    snapshot = project.model_copy(update={"compositions": {**project.compositions, **changes}})
    from motionforge.schema.temporal import transition_windows
    transition_windows(snapshot)
    return snapshot


def window_ranges(windows, fps, total, frame_range=None):
    """Translate project QC windows to movie-relative frame pairs, retaining inclusive endpoints."""
    first, stop = frame_range or (0, total)
    for window in windows:
        start = round(window[0] * fps)
        end = min(total - 1, round(window[1] * fps))
        if frame_range is None and not 0 <= start < end:
            raise ValueError(f"verification window {window} covers fewer than two frames")
        start = max(first, start)
        end = min(stop - 1, end)
        if end > start:
            yield start - first, end - first
