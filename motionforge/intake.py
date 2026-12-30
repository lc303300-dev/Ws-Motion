"""Read-only intake projection. A planning suggestion never grants execution rights."""
from __future__ import annotations

import math
import re
from copy import deepcopy

_AUDIO = ("musicProvided", "generateMusic", "generateSoundEffects")
_FIELDS = ("duration", "ratio", "backgroundMode", "videoBackground", "audio")


def _object(data):
    return data if isinstance(data, dict) else {}


def _view(raw):
    if not isinstance(raw, dict):
        raise ValueError("开工记录须为对象")
    version = raw.get("intakeVersion", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("未知开工记录格式，请保留原件并核对版本")
    if version == 1:
        if "authorization" in raw or "decisions" in raw:
            raise ValueError("分项授权须声明 intakeVersion=2，不能回退为旧确认")
        plan = deepcopy(raw)
        answered = raw.get("confirmed") is True
    else:
        spec, choices, grant = map(_object, (raw.get("specification"), raw.get("decisions"),
                                             raw.get("authorization")))
        answered = grant.get("source") == "user" and grant.get("answered") is True
        plan = {k: spec[k] for k in ("duration", "ratio") if k in spec}
        plan.update({k: deepcopy(choices[k]) for k in ("backgroundMode", "videoBackground", "audio")
                     if k in choices})
        plan["shots"] = deepcopy(raw.get("shots", {}))
        plan.update(intakeVersion=2, specification=spec, decisions=choices, authorization=grant)
    return version, plan, answered


def _summary(plan):
    """Avoid copying any prompt, attachment, account or arbitrary audio metadata."""
    result = {}
    duration = plan.get("duration")
    if type(duration) in (int, float) and math.isfinite(duration) and duration > 0:
        result["duration"] = duration
    ratio = plan.get("ratio")
    if isinstance(ratio, str) and re.fullmatch(r"[1-9]\d*:[1-9]\d*", ratio):
        result["ratio"] = ratio
    if plan.get("backgroundMode") in ("provided", "camera", "dreamina"):
        result["backgroundMode"] = plan["backgroundMode"]
    if type(plan.get("videoBackground")) is bool:
        result["videoBackground"] = plan["videoBackground"]
    audio = _object(plan.get("audio"))
    if audio:
        result["audio"] = {k: audio[k] for k in _AUDIO if type(audio.get(k)) is bool}
    return result


def confirmed_summary(raw):
    """Compact handoff. Keep legacy confirmed unchanged, never manufacture it for v2."""
    try:
        version, plan, answered = _view(raw)
    except ValueError:
        return None
    if not answered:
        return None
    if version == 1:
        return dict(confirmed=True, **_summary(plan))
    return dict(intakeVersion=2, answered=True, scope=_scope(raw), **_summary(plan))


def _scope(raw):
    grant = _object(raw.get("authorization"))
    scope = {k: grant[k] for k in ("backgrounds", "upload") if type(grant.get(k)) is bool}
    if isinstance(grant.get("videoPages"), list):
        scope["videoPages"] = [p for p in grant["videoPages"] if isinstance(p, str) and re.fullmatch(r"p\d{2,}", p)]
    model = grant.get("musicModel")
    if isinstance(model, str) and re.fullmatch(r"sound|suno/chirp-v[0-9][a-z0-9.-]*", model):
        scope["musicModel"] = model
    return scope


def review_intake(raw, *, require_reply=True):
    """Plan questions only. The alternate policy is for isolated comparisons."""
    version, plan, answered = _view(raw)
    view = _summary(plan)
    audio = view.get("audio", {})
    missing = [k for k in ("duration", "ratio", "videoBackground") if k not in view]
    if ("musicProvided" not in audio or "generateMusic" not in audio or
            audio["musicProvided"] and audio["generateMusic"]):
        missing.append("music")
    questions = list(missing)
    if require_reply and not answered:
        questions = ["videoBackground", "duration", "ratio"] + (["music"] if "music" in missing else [])
    if raw.get("intent", "produce") != "produce":
        state, questions = "discussion", []
    elif raw.get("reviewFirst", False) is not False:
        state, questions = "preview", []
    else:
        for field in ("targetAmbiguous", "creativeChoice"):
            if raw.get(field) is True:
                questions.append(field)
        state = "ask" if questions else "check-scope"
    return dict(intakeVersion=version, answered=answered, state=state, missing=missing,
                questions=questions, readOnly=True, scope=_scope(raw) if answered and version == 2 else {},
                specification={k: view[k] for k in ("duration", "ratio") if k in view},
                decisions={k: view[k] for k in _FIELDS[2:] if k in view},
                source=("legacy-confirmed" if version == 1 else "user") if answered else "unconfirmed")


def approval(raw, *, operation="backgrounds", model=None):
    """Validate only the requested operation. Shot content validation stays with the importer."""
    version, plan, answered = _view(raw)
    if not answered:
        raise ValueError("需要记录用户已确认的开工问答")
    if (raw.get("intent", "produce") != "produce" or raw.get("reviewFirst", False) is not False
            or raw.get("targetAmbiguous") or raw.get("creativeChoice")):
        raise ValueError("当前仅可讨论、预览或等待用户决定")
    view = _summary(plan)
    if "duration" not in view:
        raise ValueError("开工问答须记录有效的成片时长")
    audio = view.get("audio", {})
    grant = _object(raw.get("authorization"))
    if operation == "music":
        if not all(k in audio for k in ("musicProvided", "generateMusic")):
            raise ValueError("开工问答须明确是否沿用音乐和是否生成新配乐")
        if not audio["generateMusic"] or audio["musicProvided"]:
            raise ValueError("仅在已确认生成新配乐且未沿用音乐时制作配乐")
        if version == 2 and grant.get("musicModel") != (model or "sound"):
            raise ValueError("本次配乐模型不在用户确认范围内")
        return plan
    if operation != "backgrounds":
        raise ValueError("未知开工操作")
    if "ratio" not in view:
        raise ValueError("开工问答须记录有效的画幅比例")
    if "videoBackground" not in view:
        raise ValueError("开工问答须明确是否制作视频底图")
    if version == 2 and grant.get("backgrounds") is not True:
        raise ValueError("用户尚未确认底图制作")
    shots = _object(plan.get("shots"))
    generated = [page for page, item in shots.items() if _object(item).get("mode") == "generate"]
    if generated:
        if not view["videoBackground"]:
            raise ValueError("缺少视频底图生成授权")
        if "generateSoundEffects" not in audio:
            raise ValueError("视频底图须记录是否生成同步音效")
        if version == 2:
            pages = grant.get("videoPages")
            if not isinstance(pages, list) or any(page not in pages for page in generated):
                raise ValueError("视频生成镜号超出用户确认范围")
            if grant.get("upload") is not True:
                raise ValueError("用户尚未同意为本次生成上传底图")
    return plan
