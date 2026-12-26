"""Project-backed story board. Reads never materialize a plan or change the edit."""
from copy import deepcopy
from hashlib import sha256
from math import ceil, floor

from motionforge.schema.story import Shot, Take
from . import story_episode

COMMANDS = {
    **story_episode.COMMANDS,
    "storyShot": "id title summary layerId episode scene characters unit beats",
    "storyOrder": "ids",
    "storyTake": "shot take",
    "storyPick": "shot takeId",
    "storyBackup": "shot takeId backup",
    "storyDirection": "shot direction",
    "storySync": "shot takeId useTrim",
    "storyResult": "taskId assetId",
    "storySegments": "shot takeId segments trim",
    "storyBatch": "batch provider jobs",
    "storyDrama": "episode script prompts characters batch",
    "storyAssemble": "stillSeconds",
    "storyEpisodeCut": "episode stillSeconds append",
}

HELP = {
    **story_episode.HELP,
    "storySegments": "Save non-destructive segments [{id,title,start,end}] and optional trim {start,end} or null in source seconds.",
    "storyBatch": "Register multiple {shot,take} jobs with a batch and provider. Each needs unique taskId. No network or generation.",
    "storyDrama": "Import a validated drama-check task table (script text) and optional prompts as an episode. No generation.",
    "storyShot": "Upsert by stable id. First explicit shot starts a plan. Use existing layerId to link Motion/Cut.",
    "storyOrder": "Reorder the plan with each shot id once. Timeline stays unchanged.",
    "storyTake": "Upsert {id,label?,status,taskId?,submitId?,provider?,batch?,purpose?,ratio?,prompt?,model?,refs?:[{assetId,label?,nodeId?}],progress?,error?,assetId?}. Use stable taskId, real submitId, verbatim submitted prompt and ordered media refs when available. Purpose picture/reference/audio. Ready takes are immutable.",
    "storyResult": "Resolve exactly one registered taskId to an imported assetId. Does not select or change the timeline.",
    "storyPick": "Select a ready take, null clears selection. Does not change the timeline.",
    "storyBackup": "Set or clear a user's alternate take with backup:true/false without replacing the selection.",
    "storyDirection": "Attach a shot-plan row as direction, with optional borrow, exclude, protect. Set to null to detach.",
    "storySync": "Sync selected asset while preserving edit points, effects and audio. Optional useTrim:true also moves mediaStart to a checked source range.",
    "storyAssemble": "Build an empty main timeline from all selected takes in story order. Images need stillSeconds.",
    "storyEpisodeCut": "Place a fully selected, unlinked episode on an empty timeline. Set append:true only with explicit authorization to append after an existing edit.",
}


def _id(prefix, value):
    return prefix + sha256(value.encode("utf-8")).hexdigest()[:20]


def timeline(doc):
    layers = [x for x in doc["compositions"]["main"]["layers"] if x.get("enabled", True)]
    # Avoid making titles, decorative overlays and logos into separate story beats.
    pictures = [x for x in layers if x["type"] in ("video", "precomp")]
    if not pictures:
        pictures = [x for x in layers if x["type"] == "image"]
    if not pictures:
        seen = set()
        for x in sorted(layers, key=lambda l: l.get("in", 0)):
            group = x.get("group") or x.get("in", 0)
            if x["type"] != "null" and group not in seen:
                seen.add(group)
                pictures.append(x)
    for x in sorted(pictures, key=lambda l: l.get("in", 0)):
        yield dict(id=_id("clip-", x["id"]), layerId=x["id"],
                   title=((x.get("name") or "").strip() or (x.get("text") or "").strip()[:120] or x["id"])[:512],
                   summary=(x.get("group") or "")[:4000], takes=[])


def ordered(doc):
    if not doc.get("story"):
        return list(timeline(doc))
    if not doc.get("storyFollowTimeline"):
        return doc["story"]
    saved = {s["id"]: s for s in doc["story"]}
    result = []
    for row in timeline(doc):
        existing = saved.pop(row["id"], None)
        if existing:
            row.update(takes=existing.get("takes", []), selected=existing.get("selected"))
            if existing.get("direction"):
                row["direction"]=existing["direction"]
        result.append(row)
    # A deleted clip must never discard the user's candidates or feedback.
    result.extend(s for s in saved.values() if s.get("takes") or s.get("direction"))
    return result


def board(doc):
    layers = {x["id"]: x for x in doc["compositions"]["main"]["layers"]}
    result = []
    for raw in ordered(doc):
        shot = Shot.model_validate(raw).model_dump()
        if shot.get("direction"):
            from motionforge.shot_plan import review_shot
            shot["route"]=review_shot(shot["direction"])
        layer = layers.get(shot["layerId"])
        shot["clip"] = None
        if layer:
            asset = layer.get("assetId") if layer["type"] in ("image", "video") else None
            shot["clip"] = dict(id=layer["id"], name=layer.get("name"), assetId=asset,
                                start=layer.get("in", 0), end=layer.get("out") or doc["meta"]["duration"],
                                mediaStart=layer.get("mediaStart", 0), enabled=layer.get("enabled", True))
            if asset and not any(t["assetId"] == asset and t["purpose"]=="picture" for t in shot["takes"]):
                shot["takes"].insert(0, Take(id=_id("source-", asset), assetId=asset, label="原片").model_dump())
        for t in shot["takes"]:
            if t["assetId"]:
                media = doc["assets"][t["assetId"]]
                t.update(kind=media["type"], duration=media.get("duration"), fps=media.get("fps"))
            for ref in t["refs"]:
                media = doc["assets"][ref["assetId"]]
                ref["kind"] = media["type"]
                if not ref.get("label"):
                    ref["label"] = media["src"].replace("\\", "/").rsplit("/", 1)[-1]
                if media.get("duration"):
                    ref["duration"] = media["duration"]
        shot["resources"] = [t for t in shot["takes"] if t["purpose"]!="picture"]
        shot["takes"] = [t for t in shot["takes"] if t["purpose"]=="picture"]
        result.append(shot)
    return result


def find(items, key):
    item = next((x for x in items if x["id"] == key), None)
    if not item:
        raise ValueError(f"找不到镜头或候选 {key}")
    return item


def has_edit(doc):
    main = doc["compositions"]["main"]
    return bool(main["layers"] or doc.get("audio", {}).get("tracks") or doc.get("adjustments")
                or doc["meta"].get("motionWindows") or doc["meta"].get("stillWindows"))


def ready_for_cut(shot):
    return (bool(shot.get("selected")) or (shot.get("ad") or {}).get("mode") == "black") and not shot.get("layerId")


def can_assemble(doc):
    return bool(doc.get("story")) and not has_edit(doc) and all(
        ready_for_cut(s) for s in doc["story"])


def assemble(doc, still_seconds, *, episode=None, append=False):
    main = doc["compositions"]["main"]
    shots = doc.get("story", [])
    if episode is not None:
        if not isinstance(episode, str) or not episode.strip():
            raise ValueError("请指定一集")
        shots = [s for s in shots if s.get("episode")==episode]
        if not shots or not all(map(ready_for_cut, shots)):
            raise ValueError("本集需要完整选片，已经排入剪辑的组不能重复追加")
        if append is not has_edit(doc):
            raise ValueError("当前时间线与预期不符，请重新核对是排入空时间线还是追加到片尾")
    elif append or not can_assemble(doc):
        raise ValueError("仅支持空时间线，请先完整选片并核对镜头关联")
    fps = doc["meta"]["fps"]
    frames = 0
    if append:
        old_end = doc["meta"]["duration"]
        frames = ceil(old_end*fps - 1e-7)
        for layer in main["layers"]:
            if layer.get("out") is None:
                layer["out"] = old_end
            elif layer["out"] > old_end+1e-7:
                raise ValueError("原工程有跨过片尾的图层，请先核对剪点")
    # Round accumulated cut points, not individual lengths. A 60 fps plan may be cut at 25 fps.
    exact = float(frames)
    for shot in shots:
        ad = shot.get("ad")
        black = bool(ad and ad["mode"]=="black" and not shot.get("selected"))
        take = {} if black else find(shot["takes"], shot["selected"])
        asset = {} if black else doc["assets"][take["assetId"]]
        trim = take.get("trim")
        seconds = (trim["end"]-trim["start"] if trim else
                   ad["frames"]/ad["fps"] if ad else
                   asset.get("duration") if asset["type"] == "video" else still_seconds)
        if type(seconds) not in (int, float) or seconds*fps < 1-1e-7:
            raise ValueError("需核对视频时长或指定图片停留秒数 stillSeconds")
        if ad and not trim and asset.get("type")=="video" and (asset.get("duration") or 0)+1e-7 < seconds:
            raise ValueError(f"{shot['title']} 短于分镜时长，请选择取用范围或换片")
        start = frames / fps
        exact += seconds*fps if ad else floor(seconds*fps + 1e-7)
        frames = round(exact)
        shot["layerId"] = _id("story-", shot["id"])
        picture = (dict(type="solid", fill="#000000", width=main["width"], height=main["height"]) if black
                   else dict(type=asset["type"], assetId=take["assetId"], mediaStart=trim["start"] if trim else 0,
                             fit="cover" if ad else "contain"))
        main["layers"].append({"id": shot["layerId"], **picture,
            "name": shot["title"], "group": "/".join(filter(None, ["剧情", shot.get("episode"), shot.get("scene")])),
            "in": start, "out": frames / fps})
    main["duration"] = doc["meta"]["duration"] = frames / fps


def apply(doc, edit):
    op = edit["op"]
    if edit.keys() - {"op", *COMMANDS[op].split()}:
        raise ValueError(f"{op} 允许字段 {COMMANDS[op]}")
    if op == "storyAssemble":
        return assemble(doc, edit.get("stillSeconds"))
    if op == "storyEpisodeCut":
        if not edit.get("episode"):
            raise ValueError("请先选集")
        return assemble(doc, edit.get("stillSeconds"), episode=edit["episode"], append=edit.get("append",False))
    if op == "storyBatch":
        jobs=edit["jobs"]
        if (not isinstance(jobs,list) or not 1 <= len(jobs) <= 128 or
                not isinstance(edit.get("batch"),str) or not edit["batch"].strip()
                or not isinstance(edit.get("provider"),str) or not edit["provider"].strip()):
            raise ValueError("请提供批次名和 1–128 个任务")
        seen=set()
        for job in jobs:
            if (not isinstance(job,dict) or set(job)!={"shot","take"} or not isinstance(job["take"],dict)
                    or not job["take"].get("taskId")):
                raise ValueError("批次需提供 shot、take 和唯一 taskId")
            value={"status":"pending",**job["take"],"batch":edit["batch"],"provider":edit["provider"]}
            if value["taskId"] in seen:
                raise ValueError("批次任务 ID 重复")
            seen.add(value["taskId"])
            apply(doc,dict(op="storyTake",shot=job["shot"],take=value))
        return
    if op == "storyDrama" or op in story_episode.COMMANDS:
        return story_episode.apply(doc, edit)
    if op == "storyResult":
        task = edit["taskId"]
        matches = [(s,v) for s in doc.get("story", []) for v in s.get("takes", [])
                   if task and v.get("taskId") == task]
        if len(matches) != 1:
            raise ValueError("请先登记唯一的生成任务 ID")
        shot, take = matches[0]
        if take.get("assetId") == edit["assetId"] and take.get("assetId"):
            return
        return apply(doc, dict(op="storyTake", shot=shot["id"], take=dict(
            id=take["id"], status="ready", progress=100, error="", assetId=edit["assetId"])))
    if op == "storyShot":
        if doc.get("storyFollowTimeline") or (not doc.get("story") and
                                               (edit.get("episode") or edit["id"].startswith("clip-"))):
            doc["story"] = ordered(doc)
            doc.pop("storyFollowTimeline", None)
        shots = doc.setdefault("story", [])
        shot = next((s for s in shots if s["id"] == edit["id"]), None)
        if shot is None:
            shot = {"takes": []}
            shots.append(shot)
        shot.update(deepcopy({k: v for k, v in edit.items() if k != "op"}))
        Shot.model_validate(shot)
        return
    if not doc.get("story") or doc.get("storyFollowTimeline"):
        doc["story"] = ordered(doc)
        doc["storyFollowTimeline"] = True
    shots = doc["story"]
    if op == "storyOrder":
        doc.pop("storyFollowTimeline", None)
        ids = edit["ids"]
        if not isinstance(ids, list) or len(ids) != len(shots) or set(ids) != {s["id"] for s in shots}:
            raise ValueError("请按剧情顺序提供所有镜头 ID，各一次")
        order = {key: i for i, key in enumerate(ids)}
        shots.sort(key=lambda s: order[s["id"]])
        return
    shot = find(shots, edit["shot"])
    takes = shot.setdefault("takes", [])
    if op == "storyDirection":
        shot["direction"] = deepcopy(edit["direction"])
        Shot.model_validate(shot)
        return
    if op == "storySegments":
        key = edit["takeId"]
        source = find(find(board(doc),shot["id"])["takes"],key)
        if source.get("kind")!="video" or not ({"segments","trim"} & edit.keys()):
            raise ValueError("请选择已完成视频并指定分镜或取用范围")
        if not any(v["id"]==key for v in takes):
            takes.insert(0,dict(id=key,label=source["label"],assetId=source["assetId"]))
        take=find(takes,key)
        take.update({k:deepcopy(edit[k]) for k in ("segments","trim") if k in edit})
        Take.model_validate(take)
        return
    if op == "storyTake":
        incoming = edit["take"]
        old = next((v for v in takes if v["id"] == incoming["id"]), None)
        if incoming["id"].startswith("source-"):
            raise ValueError("source- 是时间线保留前缀")
        value = {**(old or {}), **deepcopy(incoming)}
        Take.model_validate(value)
        starting = (not old or old.get("refs") != value.get("refs")
                    or (not old.get("submitId") and value.get("submitId"))
                    or (old.get("status") in {"pending", "failed"} and value.get("status") == "generating"))
        if shot.get("episode") and starting:
            from .story_materials import disabled_assets
            if disabled_assets(doc, shot["episode"]).intersection(r["assetId"] for r in value.get("refs", [])):
                raise ValueError("本集已停用此参考素材，请更换后再登记新任务")
        if old is None:
            takes.append(value)
        elif old.get("assetId") and value != old:
            raise ValueError("已完成候选不可覆盖，请追加新 ID")
        elif old.get("taskId") and old["taskId"] != value.get("taskId"):
            raise ValueError("同一候选不可更改生成任务")
        elif old.get("originProject") and old["originProject"] != value.get("originProject"):
            raise ValueError("同一候选不可更改发起任务的工程版本")
        elif old.get("submitId") and old["submitId"] != value.get("submitId"):
            raise ValueError("同一候选不可更改已提交的生成任务")
        else:
            old.update(value)
        return
    if op in ("storyPick","storyBackup"):
        key = edit["takeId"]
        if op == "storyBackup" and (not key or type(edit.get("backup")) is not bool):
            raise ValueError("请提供候选编号和是否备选")
        if key is not None:
            current = find(board(doc), shot["id"])
            take = find(current["takes"], key)
            if not take["assetId"]:
                raise ValueError("候选尚未完成")
            if not any(v["id"] == key for v in takes):
                takes.insert(0, dict(id=key, label=take["label"], assetId=take["assetId"]))
        if op == "storyBackup":
            if key==shot.get("selected") and edit["backup"]:
                raise ValueError("已采用的版本不需要再设备选")
            find(takes,key)["backup"]=edit["backup"]
        else:
            shot["selected"] = key
            if key and find(takes,key).get("backup"):
                find(takes,key).pop("backup")
        return
    if not edit["takeId"] or edit["takeId"] != shot.get("selected"):
        raise ValueError("请核对当前采用版本")
    take = find(takes, edit["takeId"])
    layer = find(doc["compositions"]["main"]["layers"], shot.get("layerId"))
    asset = doc["assets"][take["assetId"]]
    if layer["type"] != asset["type"] or layer["type"] not in ("image", "video"):
        raise ValueError("只可同步同类型画面，请由 Agent 编排新镜头")
    if type(edit.get("useTrim", False)) is not bool:
        raise ValueError("useTrim 需要布尔值")
    if edit.get("useTrim"):
        span = take.get("trim")
        if not span or layer["type"] != "video":
            raise ValueError("请先在分镜中确定取用范围")
        if layer.get("timeRemap") or layer.get("loop") or layer.get("playbackRate", 1) <= 0:
            raise ValueError("有循环、倒放或时间重映射，请由 Agent 核对剪辑")
        seconds = (layer.get("out") or doc["meta"]["duration"]) - layer.get("in",0)
        if seconds*layer.get("playbackRate",1) > span["end"]-span["start"]+1e-7:
            raise ValueError("取用范围短于现有剪辑。请扩大范围，或让 Agent 调整剪点。")
        layer["mediaStart"] = span["start"]
    if layer["assetId"] == take["assetId"]:
        return
    if layer["type"] == "video" and (not asset.get("duration") or layer.get("playbackRate", 1) < 0):
        raise ValueError("请由 Agent 核对原片时长或倒放范围")
    # Preserve the old source as a choice, even after a second replacement.
    previous = layer["assetId"]
    if not any(v.get("assetId") == previous and v.get("purpose","picture")=="picture" for v in takes):
        takes.insert(0, dict(id=_id("source-", previous), label="原片", assetId=previous))
    layer["assetId"] = take["assetId"]


def edit_context(doc, shots, shot, take, seconds):
    """Map a source note only when the timeline relation is unambiguous."""
    index = next(i for i,s in enumerate(shots) if s["id"] == shot["id"])
    def neighbor(at):
        if 0 <= at < len(shots):
            return {k:shots[at][k] for k in ("id","title","layerId")}
        return None
    context = dict(before=neighbor(index-1), after=neighbor(index+1), sequenceTime=None, tracks=[])
    clip = shot["clip"]
    if not clip or not clip["enabled"]:
        return context
    # Independent takes and remapped material cannot silently inherit a timestamp from the live cut.
    at = None
    if take and take.get("assetId") and take.get("purpose")=="picture" and take["assetId"]==clip["assetId"]:
        layer = find(doc["compositions"]["main"]["layers"],clip["id"])
        rate = layer.get("playbackRate",1)
        if not layer.get("loop") and not layer.get("timeRemap") and rate>0 and take.get("kind")=="video":
            time = clip["start"]+(seconds-clip["mediaStart"])/rate
            if clip["start"]<=time<clip["end"]:
                at = round(time,6)
    context["sequenceTime"] = at
    for track in doc.get("audio",{}).get("tracks",[]):
        start = track.get("start",0)
        end = start + track["dur"]
        if track.get("enabled",True) and start < clip["end"] and end > clip["start"]:
            context["tracks"].append(dict(id=track["id"], assetId=track["assetId"], group=track["group"],
                                          start=start, end=end, comment=track.get("comment","")[:200],
                                          atNote=at is not None and start<=at<end))
    return context
