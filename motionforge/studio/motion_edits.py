"""Stable-layer animation operations shared by Studio, MCP and offline edit."""
import math

from motionforge.core.animation import FIELDS
from motionforge.core.easing import value_at
from motionforge.core.motion import bake, measure, signature
from motionforge.schema.project import Keys, Layer, MotionRecipe
from .cut_retime import number

COMMANDS = {
    "keyframe": "target path keys remove detach",
    "retimeKeys": "target path start end origin factor delta stagger detach",
    "animate": "target path expression params start end stagger replace reference dynamics",
}
HELP = {
    "rhythm": "Inspect an enabled audio:id over start/end seconds. Reads transients and estimates regular spacing. Use reference:{target:'audio:id',path:'pulse' or 'level'} with animate.",
    "motionCheck": "Render a layer:id and overlying alpha, up to 120 frames from start to end (exclusive). Optional edits are simulated only. audio:'audio:id' compares onsets with nearby visual changes. details:true lists frames.",
    "keyframe": "Upsert keys:[{t,v,ease?}] or remove:[seconds]. Omitted ease/v keeps existing. detach:true discards recipe.",
    "retimeKeys": "Inclusive start/end. origin+(t-origin)*factor+delta+i*stagger. Positive factor. detach:true discards recipe.",
    "animate": "Scalar expression at project fps. t elapsed, time absolute, u 0..1, i index, n count, base original, pi/tau. sin cos exp sqrt abs min max mix clamp smooth noise spring. reference:{target,path} snapshots a curve or audio pulse/level for ref(time-lag). dynamics:{frequency,damping,initial,velocity} for spring follow. params object. start/end seconds, stagger per target. replace:true to replace an existing track. Omit expression to tune recipe.",
    "motion": "Read target and paths (e.g. ['transform.position','transform.x','effects.0.blur']), optional start/end and times:[seconds]. Local speed, acceleration, holds and reversals. limit/offset page layers.",
}


def resolve(row, path):
    if not row["key"].startswith("layer:") or not isinstance(path, str):
        raise ValueError("动效需要图层和属性路径")
    raw = row["item"]
    obj = Layer.model_validate(raw)
    parts = path.split(".")
    name = parts[-1]
    if len(parts) == 2 and parts[0] in ("transform", "trim", "stroke", "shimmer"):
        obj = getattr(obj, parts[0])
        raw = raw.get(parts[0])
    elif len(parts) == 3 and parts[0] in ("effects", "masks") and parts[1].isdecimal():
        index = int(parts[1])
        obj = getattr(obj, parts[0])[index]
        raw = raw[parts[0]][index]
    elif len(parts) != 1:
        raise ValueError(f"属性路径无效 {path}")
    if name not in FIELDS.get(type(obj), ()):
        raise ValueError(f"未找到可动画属性 {path}")
    return raw, name, getattr(obj, name)


def key_edit(current, edit, index):
    if isinstance(current, Keys):
        if current.recipe and not edit.get("detach"):
            raise ValueError("请用 animate 调参，转为手工关键帧须显式 detach:true")
        track = current.model_dump(mode="json", exclude_none=True, exclude={"recipe"})
    else:
        track = {"k": []}
    keys = track["k"]
    if edit["op"] == "keyframe":
        changes, removes = edit.get("keys", []), edit.get("remove", [])
        if not isinstance(changes, list) or not isinstance(removes, list) or not (changes or removes):
            raise ValueError("请提供 keys 或 remove 数组")
        touched = set()
        by_time = {round(k["t"], 9): k for k in keys}
        if len(by_time) != len(keys):
            raise ValueError("原关键帧过于接近")
        for t in removes:
            t = round(number(t), 9)
            if by_time.pop(t, None) is None:
                raise ValueError(f"找不到 {t}s 的关键帧")
            touched.add(t)
        for change in changes:
            if not isinstance(change, dict) or change.keys()-{"t", "v", "ease"}:
                raise ValueError("关键帧需要 t、v 或 ease")
            t = round(number(change["t"]), 9)
            if t in touched:
                raise ValueError("不能重复编辑同一时刻")
            touched.add(t)
            old = by_time.get(t, {})
            if len(change) == 1 or ("v" not in old and "v" not in change):
                raise ValueError("新增关键帧需要 v，修改时提供 v 或 ease")
            by_time[t] = {**old, **change, "t": old.get("t", change["t"])}
        track["k"] = [by_time[t] for t in sorted(by_time)]
        if not track["k"]:
            raise ValueError("不能清空曲线，改回静态值请用 set")
    else:
        factor = number(edit.get("factor", 1))
        delta = number(edit.get("delta", 0)) + index*number(edit.get("stagger", 0))
        if not keys or factor <= 0:
            raise ValueError("retimeKeys 需要已有曲线和正倍率")
        start = number(edit.get("start", keys[0]["t"]))
        end = number(edit.get("end", keys[-1]["t"]))
        origin = number(edit.get("origin", start))
        selected = [k for k in keys if start <= k["t"] <= end]
        if not selected:
            raise ValueError("给定时间范围内无关键帧")
        for k in selected:
            k["t"] = round(origin+(k["t"]-origin)*factor+delta, 9)
        if keys[0]["t"] < 0 or any(a["t"] >= b["t"] for a, b in zip(keys, keys[1:])):
            raise ValueError("时间调整会产生负时间、重叠或交叉")
    return track


def snapshot(row, ref):
    if ref.keys() != {"target", "path"} or row["key"] != ref["target"]:
        raise ValueError("reference 需要单个图层稳定 ID 和 path")
    value = resolve(row, ref["path"])[2]
    if not isinstance(value, Keys) or not isinstance(value.k[0].v, (float, int)):
        raise ValueError("reference 需要已有标量动画曲线")
    return dict(**ref, samples=value.k, loop=value.loop)


def animate(row, current, edit, i, count, fps, budget, reference):
    old = current.recipe if isinstance(current, Keys) else None
    if old and not edit.get("replace"):
        if old.signature != signature(current):
            raise ValueError("生成后曲线已修改，拒绝覆盖。核对后用 replace:true 创建新公式")
        if "stagger" in edit:
            raise ValueError("调整已有公式请用绝对 start/end，重新错峰用 replace:true")
        data = old.model_dump()
        if "expression" in edit:
            data.update(expression=edit["expression"], params={})
    else:
        if isinstance(current, Keys) and not edit.get("replace"):
            raise ValueError("替换现有曲线须显式 replace:true，可用 base 引用原值")
        source = current.k if isinstance(current, Keys) else current
        if not isinstance(current.k[0].v if isinstance(current, Keys) else current, (int, float)):
            raise ValueError("animate 仅支持标量，其他属性请用 keyframe")
        data = dict(expression=edit["expression"], params={}, index=i, count=count, source=source,
                    sourceLoop=current.loop if isinstance(current, Keys) else None, signature="",
                    start=row["start"], end=row["end"])
    delay = i*number(edit.get("stagger", 0))
    for name in ("start", "end"):
        data[name] = number(edit.get(name, data[name])) + delay
    if not row["start"] <= data["start"] < data["end"] <= row["end"] + 1e-8:
        raise ValueError(f"{row['key']} 错峰后运动须位于图层范围内，请预留时长")
    budget -= math.ceil((data["end"]-data["start"])*fps)+2
    if budget < 0:
        raise ValueError("批次采样超出 100000 点，请缩短时间窗或减少目标")
    params = edit.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("params 需要参数对象")
    data["params"].update({k: number(v) for k, v in params.items()})
    if "reference" in edit:
        data["reference"] = reference
    if "dynamics" in edit:
        settings = edit["dynamics"]
        if settings is not None:
            if not isinstance(settings, dict):
                raise ValueError("dynamics 需为对象或 null")
            settings = {**(data.get("dynamics") or {}), **{k: number(v) for k, v in settings.items()}}
        data["dynamics"] = settings
    if data.get("reference"):
        budget -= len(data["reference"]["samples"])
        if budget < 0:
            raise ValueError("批次含参考曲线超过 100000 点")
    return bake(MotionRecipe.model_validate(data), fps), budget


def apply_motion(selected, edit, fps, budget, reference=None):
    if not selected:
        raise ValueError("未找到目标图层")
    for flag in ("detach", "replace"):
        if flag in edit and type(edit[flag]) is not bool:
            raise ValueError(f"{flag} 需要布尔值")
    if isinstance(edit["target"], list):
        order = {key: i for i, key in enumerate(edit["target"])}
        selected.sort(key=lambda row: order[row["key"]])
    for i, row in enumerate(selected):
        raw, name, current = resolve(row, edit["path"])
        if raw is None:
            raw = row["item"].setdefault("transform", {})
        if edit["op"] == "animate":
            raw[name], budget = animate(row, current, edit, i, len(selected), fps, budget, reference)
        else:
            raw[name] = key_edit(current, edit, i)
    return budget


def report(row, path, fps, request):
    position = path == "transform.position"
    _, _, value = resolve(row, "transform.x" if position else path)
    y = resolve(row, "transform.y")[2] if position else None
    curve = isinstance(value, Keys)
    info = dict(key=row["key"], path=path, keyCount=len(value.k) if curve else 0)
    if position:
        del info["keyCount"]
    elif curve:
        info.update(range=[value.k[0].t, value.k[-1].t], loop=value.loop)
        if value.recipe:
            info["recipe"] = value.recipe.model_dump(exclude={"source", "sourceLoop", "signature", "reference"})
            if value.recipe.reference:
                info["recipe"]["reference"] = value.recipe.reference.model_dump(include={"target","path"})
            info["modified"] = signature(value) != value.recipe.signature
    at = request.get("times", [])
    if not isinstance(at, list) or len(at) > 64:
        raise ValueError("times 需要最多 64 个秒数")
    if at:
        info["values"] = [value_at(value, number(t)) if not position else
                          [value_at(value, number(t)), value_at(y, t)] for t in at]
    a = number(request.get("start", row["start"]))
    b = number(request.get("end", row["end"]))
    if not row["start"] <= a < b <= row["end"]+1e-8:
        raise ValueError("分析区间须在图层范围内")
    if isinstance(value_at(value, a), (float, int, tuple)):
        info["window"] = [a, b]
        info["metrics"] = measure(value, a, b, fps, y=y)
    return info


def shift_recipe(track, delta):
    """Translate an intact recipe with its layer, retaining the captured base."""
    current = Keys[float].model_validate(track)
    recipe = current.recipe
    if signature(current) != recipe.signature or recipe.start+delta < -1e-8:
        return False
    recipe.start = max(0, round(recipe.start+delta, 9))
    recipe.end = round(recipe.end+delta, 9)
    recipe.sourceOffset += delta
    for k in current.k:
        k.t = max(0, round(k.t+delta, 9))
    recipe.signature = signature(current)
    track.update(current.model_dump(mode="json", exclude_none=True, exclude_defaults=True))
    return True
