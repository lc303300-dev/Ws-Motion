"""Compute explicit targets from an Agent's bounded, versioned host observation.

These plans never invoke a plug-in. Only a new reservation can precede a host
write. A retry or recovery is always a read of that reservation.
"""
import math
import re

from motionforge.agent_output import public
from .native_log import clean_text

_FIELDS = re.compile(r"[\w.-]{1,64}")
_PRIVATE = re.compile(
    r"(?i)(?:[A-Z]:[/\\]|\\\\|(?:^|\s)/(?:[^/\s]+/)|://|(?:^|\s)sk-[\w-]{8,}|bearer\s|"
    r"access.?token|password|cookie|api.?key|authorization|secret|credential|private.?key|"
    r"(?:^|[?&])token=)"
)


def label(value, name, *, limit=128, blank=False):
    if (not isinstance(value, str) or len(value) > limit or (not blank and not value.strip())
            or any(ord(c) < 32 for c in value) or not clean_text(value) or _PRIVATE.search(value)):
        raise ValueError(f"{name} 需要简短的本地标识或文字，请勿提供路径、网址或凭据。")
    return value


def names(values, name, *, fields=False):
    if not isinstance(values, list) or len(values) > 64:
        raise ValueError(f"{name} 应是简短的列表。")
    result = []
    for value in values:
        value = label(value, name)
        if fields and (not _FIELDS.fullmatch(value) or not public({value: 1})
                       or value in ("constructor", "prototype", "__proto__")):
            raise ValueError("观察项需要稳定的字段名。")
        if value not in result:
            result.append(value)
    return result


def _value(value):
    if isinstance(value, str):
        return label(value, "属性值", limit=512, blank=True)
    if type(value) in (int, float, bool) and abs(value) <= 2**53 and math.isfinite(value):
        return value
    raise ValueError("只记录可核实的简短文字、数字、布尔值或一维数组。")


def observation(payload):
    values = payload.get("values")
    if not isinstance(values, dict):
        raise ValueError("请提供核对得到的属性。")
    fields = names(list(values), "values", fields=True)
    unknown = names(payload.get("unknown", []), "unknown", fields=True)
    removed = names(payload.get("removed", []), "removed", fields=True)
    if not (fields or unknown or removed):
        raise ValueError("请注明已核对、未读到或确认删除的字段。")
    if set(values) & (set(unknown) | set(removed)) or set(unknown) & set(removed):
        raise ValueError("同一属性不可同时标为已读取、未知或已删除。")
    for field in fields:
        value = values[field]
        if isinstance(value, list) and len(value) <= 256:
            for member in value:
                _value(member)
        else:
            _value(value)
    return dict(values=values, unknown=unknown, removed=removed,
                hostVersion=label(payload.get("hostVersion"), "软件版本"),
                connectorVersion=label(payload.get("connectorVersion"), "插件版本"),
                evidence=label(payload.get("evidence"), "核对依据", limit=256))


def _integer(data, key):
    if type(data.get(key)) is not int:
        raise ValueError(f"请核对整数帧 {key}。")
    return data[key]


def _target(values, field, intent):
    origin = _integer(values, field)
    if ("targetFrame" in intent) == ("deltaFrames" in intent):
        raise ValueError("请给出一个绝对目标帧或基于当前观察的相对帧数。")
    if "targetFrame" in intent:
        return _integer(intent, "targetFrame")
    return origin + _integer(intent, "deltaFrames")


def _roll(values, target):
    old = _integer(values, "cutFrame")
    delta = target - old
    if (values.get("rollSafe") is not True or not values.get("leftId") or not values.get("rightId")
            or values["leftId"] == values["rightId"]):
        raise ValueError("请先核对相邻片段、锁轨、声音链接、转场与变速，确认可按序列帧滚动。")
    # Handles are measured in sequence frames at the *current* speed.
    result = dict(cutFrame=target)
    for key, sign in (("leftFrames", 1), ("rightFrames", -1), ("tailFrames", -1), ("headFrames", 1)):
        minimum = 0 if key in ("tailFrames", "headFrames") else 1
        current = _integer(values, key)
        result[key] = current + sign * delta
        if min(current, result[key]) < minimum:
            raise ValueError("素材余量或相邻片段时长不足，无法保持总长。")
    return result


def _clock(values):
    rate = values.get("fps")
    if (not isinstance(rate, list) or len(rate) != 2 or not all(type(v) is int and v > 0 for v in rate)
            or type(values.get("dropFrame")) is not bool):
        raise ValueError("请核对帧率 [分子,分母] 与丢帧时间码标记。")
    start = _integer(values, "startFrame")
    return start, start + _integer(values, "durationFrames")


def _restore(values, link, original):
    if (not original or original["id"] != link["id"] or original["status"] != "matched"
            or (original["hostVersion"], original["connectorVersion"]) !=
            (link["hostVersion"], link["connectorVersion"])):
        raise ValueError("缺少同一目标及软件版本上已核对的原操作。")
    if any(values.get(k) != v for k, v in original["target"].items()):
        raise ValueError("相关属性已经改变，不能直接按原操作恢复。")
    if original["target"].keys() & {"cutFrame", "lastKeyFrame", "markers"}:
        for field in ("fps", "startFrame", "dropFrame", "durationFrames"):
            if values.get(field) != original["before"].get(field):
                raise ValueError("时间基准已变化，需重新定位。")
    if "cutFrame" in original["target"]:
        if any(values.get(k) != original["before"].get(k) for k in ("leftId", "rightId")):
            raise ValueError("相邻片段已变化，需重新定位。")
        return _roll(values, original["before"]["cutFrame"])
    if "lastKeyFrame" in original["target"]:
        if _integer(values, "previousKeyFrame") >= original["before"]["lastKeyFrame"]:
            raise ValueError("恢复会改变关键帧顺序，请重新核对。")
    return {k: original["before"][k] for k in original["target"]}


def plan(link, intent, original):
    """Resolve relative operations once. Recovery compares to these absolute values."""
    values, app = link["values"], link["app"]
    op = intent.get("operation")
    if op == "restore":
        target = _restore(values, link, original)
    elif op == "title" and app in ("ae", "jianying"):
        if not isinstance(values.get("text"), str):
            raise ValueError("请先核对目标文字图层。")
        target = {"text": label(intent.get("text"), "目标文字", limit=512)}
    elif op == "roll" and app == "pr":
        start, end = _clock(values)
        target = _roll(values, _target(values, "cutFrame", intent))
        if not start < target["cutFrame"] < end:
            raise ValueError("目标切点超出序列范围。")
    elif op == "marker" and app == "pr":
        start, end = _clock(values)
        frame = _integer(intent, "targetFrame")
        markers = values.get("markers")
        if not start <= frame < end or not isinstance(markers, list):
            raise ValueError("请核对已有标记和序列帧范围。")
        marker = f'{intent["requestId"]}@{frame}'
        hits = [m for m in markers if str(m).partition("@")[0] == intent["requestId"]]
        if hits and hits != [marker]:
            raise ValueError("同一请求号已有其他标记，需核对。")
        if len(markers) >= 256 and not hits:
            raise ValueError("请缩小要核对的标记范围。")
        target = {"markers": markers if hits else [*markers, marker]}
    elif op == "lastKey" and app == "ae":
        start, end = _clock(values)
        frame = _target(values, "lastKeyFrame", intent)
        if not (start <= frame < end and _integer(values, "previousKeyFrame") < frame
                and all(k in values for k in ("interpolation", "parentId", "otherKeys"))):
            raise ValueError("请核对末帧、插值、父级和其余关键帧。")
        target = {"lastKeyFrame": frame}
    else:
        raise ValueError("该软件尚不支持此项试算。")
    protect = names(intent.get("protect", []), "protect", fields=True)
    if set(target) & set(protect) or set(protect) - values.keys():
        raise ValueError("保护属性与修改冲突或缺少读数。")
    return target
