"""Opt-in temporal effects. Resolve both endpoints by stable ID, never by row number."""
from motionforge.schema.project import Shutter, TransitionOut
from motionforge.schema.temporal import transition_windows


COMMANDS = {
    "shutter": "target angle phase samples clear",
    "transition": "target to frames kind clear",
}


def _layer(doc, key):
    if isinstance(key, str) and key.startswith("layer:"):
        for item in doc["compositions"]["main"]["layers"]:
            if item["id"] == key[6:]:
                return item
    raise ValueError(f"需要单个有效的图层稳定 ID，例如 layer:shot01，收到 {key}")


def change(doc, edit, *, root=None):
    op = edit["op"]
    if op not in COMMANDS or edit.keys() - {"op", *COMMANDS[op].split()}:
        raise ValueError(f"命令或字段不支持 {op}，可用字段 {COMMANDS.get(op)}")
    item = _layer(doc, edit.get("target"))
    field = "shutter" if op == "shutter" else "transitionOut"
    values = {k: v for k, v in edit.items() if k not in {"op", "target", "clear"}}
    if type(edit.get("clear", False)) is not bool or (edit.get("clear") and values):
        raise ValueError("clear 需要布尔值，清除时只传 target 和 clear:true")
    if edit.get("clear"):
        item.pop(field, None)
    elif op == "shutter":
        item[field] = Shutter.model_validate(values).model_dump()
    else:
        values["to"] = _layer(doc, values.get("to"))["id"]
        item[field] = TransitionOut.model_validate(values).model_dump()
    return doc


def validate_sources(project, root):
    """Check the final batch once. Generic patches and retimes need the very same checks."""
    if root is None:
        return
    windows = transition_windows(project)
    if not windows:
        return
    from motionforge.core.cut_color import original
    from motionforge.core.media_video import video_clock

    ids = {key for window in windows for key in (window.left, window.right)}
    durations = {}
    for layer in project.compositions["main"].layers:
        if layer.id in ids and layer.type == "video" and layer.assetId not in durations:
            try:
                durations[layer.assetId] = video_clock(original(root, project.assets[layer.assetId]))[1]
            except (OSError, IndexError, ValueError) as exc:
                raise ValueError(f"{layer.id}: 无法核实转场原片时长，请检查素材是否在线") from exc
    if durations:
        transition_windows(project, durations=durations)
