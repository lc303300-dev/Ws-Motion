"""Compile stable-ID timeline commands into one Studio undo transaction."""
from copy import deepcopy
from uuid import uuid4

from motionforge.schema import Project
from motionforge.schema.project import GRADE_TYPES
from .cut_retime import crop_speed, mean, number, read_speed, snap, speed, timed
from .state import apply_patch
from . import audio_edits, motion_edits, source_cues, story, visual_edits

COMMANDS = {
    **story.COMMANDS,
    **motion_edits.COMMANDS,
    **visual_edits.COMMANDS,
    **audio_edits.COMMANDS,
    **source_cues.COMMANDS,
    "set": "target values", "copyGrade": "target from", "split": "target at id", "left": "target at", "right": "target at",
    "delete": "target", "trim": "target start end", "move": "target start", "shift": "target delta",
    "roll": "target at", "reorder": "target to", "pack": "",
    "speed": "target rate duration preset points lock", "replace": "target asset sourceIn inherit",
    "append": "asset sourceIn sourceOut id", "insert": "asset sourceIn sourceOut start id",
    "addLayer": "layer index", "clone": "target id delta values index",
    "addAudio": "track index", "setMeta": "values",
    "effect": "kind start end amount lut settings id enabled", "patch": "operations",
}
TRACKS = ("video", "caption", "graphic", "music", "sound", "lut", "neural")
DEFAULT_AI = dict(passes=1, strength=1, tone=.15, structure=1, original=0, profile="b", style=0, flow="High")


def track(kind, x):
    if kind == "fx":
        return x["kind"]
    if kind == "audio":
        return "music" if x["group"] == "BGM" else "sound"
    if x["type"] == "video":
        return "video"
    if x["type"] == "text" and ("字幕" in (x.get("group") or "") or "caption" in (x.get("group") or "").lower()
                                or x["id"].lower().startswith("caption")
                                or (x["id"].lower().startswith("sub") and x["id"][3:4].isdigit())):
        return "caption"
    return "graphic"


def rows(doc):
    for kind, items in (("layer", doc["compositions"]["main"]["layers"]),
                        ("audio", doc.get("audio", {}).get("tracks", [])), ("fx", doc.get("adjustments", []))):
        for i, x in enumerate(items):
            a = x.get("in", x.get("start", 0))
            b = round(a+x["dur"], 9) if kind == "audio" else x.get("out") or x.get("end") or doc["meta"]["duration"]
            yield {"key": kind+":"+x["id"], "track": track(kind, x), "start": a, "end": b,
                   "index": i, "item": x}


def select(doc, target=None):
    available = list(rows(doc))
    if target is None:
        return available
    if isinstance(target, dict):
        unknown = target.keys()-{"track", "at", "before", "after", "search", "group", "type", "range"}
        if unknown or not target:
            raise ValueError(f"选择器无效 {target}")
        if "track" in target:
            available = [r for r in available if r["track"] == target["track"]]
        for key in ("at", "before", "after"):
            if key in target:
                t = number(target[key])
                available = [r for r in available if (r["start"] <= t < r["end"] if key == "at" else
                             r["end"] <= t if key == "before" else r["start"] >= t)]
        if "range" in target:
            span = target["range"]
            if not isinstance(span, (list, tuple)) or len(span) != 2:
                raise ValueError("range 需要 [start, end] 两个数字")
            start, end = number(span[0]), number(span[1])
            if end <= start:
                raise ValueError("range 结束时间必须大于开始时间")
            available = [r for r in available if r["end"] > start and r["start"] < end]
        if "group" in target:
            wanted = str(target["group"])
            if wanted == "":
                available = [r for r in available if not (r["item"].get("group") or "").strip()]
            else:
                needle = wanted.casefold()
                available = [r for r in available if needle in str(r["item"].get("group") or "").casefold()]
        if "type" in target:
            wanted_type = str(target["type"])
            available = [
                r for r in available
                if (("audio" if r["key"].startswith("audio:")
                     else r["item"].get("kind") if r["key"].startswith("fx:")
                     else r["item"].get("type")) == wanted_type)
            ]
        if "search" in target:
            term = target["search"].casefold()
            available = [r for r in available if any(term in str(r["item"].get(k, "")).casefold()
                         for k in ("name", "group", "text", "comment", "id", "assetId"))]
        return available
    keys = [target] if isinstance(target, str) else target
    found = [r for r in available if r["key"] in keys]
    if len(found) != len(keys):
        raise ValueError("未找到目标，或存在重复 ID。请使用 layer:、audio: 或 fx: 前缀")
    return found


def summarize(doc, selected=None):
    items = list(rows(doc)) if selected is None else list(selected)
    tracks = {}
    groups = {}
    for r in items:
        tname = r["track"]
        t = tracks.setdefault(tname, {"count": 0, "start": r["start"], "end": r["end"]})
        t["count"] += 1
        t["start"] = min(t["start"], r["start"])
        t["end"] = max(t["end"], r["end"])
        gname = (r["item"].get("group") or "(ungrouped)").split("/", 1)[0]
        g = groups.setdefault(gname, {
            "group": gname,
            "_tracks": set(),
            "count": 0,
            "start": r["start"],
            "end": r["end"],
            "sampleKeys": [],
        })
        g["_tracks"].add(tname)
        g["count"] += 1
        g["start"] = min(g["start"], r["start"])
        g["end"] = max(g["end"], r["end"])
        if len(g["sampleKeys"]) < 3:
            g["sampleKeys"].append(r["key"])
    ordered_groups = [
        {
            "group": g["group"],
            "tracks": sorted(g["_tracks"]),
            "count": g["count"],
            "start": g["start"],
            "end": g["end"],
            "sampleKeys": g["sampleKeys"],
        }
        for g in sorted(groups.values(), key=lambda entry: (entry["start"], entry["group"]))
    ]
    return {
        "meta": doc["meta"],
        "totalRows": len(items),
        "assetCount": len(doc.get("assets", {})),
        "fontCount": len(doc.get("fonts", {})),
        "tracks": tracks,
        "groups": ordered_groups,
    }


def merge(item, values):
    for k, v in values.items():
        if isinstance(v, dict) and isinstance(item.get(k), dict):
            merge(item[k], v)
        else:
            item[k] = deepcopy(v)


def shift_keys(value, delta):
    if isinstance(value, list):
        for v in value:
            shift_keys(v, delta)
    if isinstance(value, dict):
        if value.get("recipe") and "k" in value and motion_edits.shift_recipe(value, delta):
            return
        for k, v in value.items():
            if k == "k" and isinstance(v, list):
                for key in v:
                    key["t"] = max(0, round(key["t"]+delta, 9))
            else:
                shift_keys(v, delta)


def bounds(row, a, b, move=False, *, doc=None):
    item, origin = row["item"], row["start"]
    if a < 0 or b <= a:
        raise ValueError("片段区间无效")
    if doc is not None and audio_edits.linked_trim(doc, row, a, b):
        return
    if row["key"].startswith("fx:"):
        item.update(start=a, end=b)
    elif row["key"].startswith("audio:"):
        if move:
            item.update(start=a, dur=round(b-a, 9))
        else:
            audio_edits.trim_track(item, a, b, a-origin)
    else:
        if move:
            shift_keys(item, a-origin)
        elif row["track"] == "video":
            if item.get("timeRemap"):
                crop_speed(item, a, b)
                return
            source, points = read_speed(item)
            item["mediaStart"] = round(source+(a-origin)*mean(points), 9)
        item.update({"in": a, "out": b})


def video_rows(doc):
    return sorted((r for r in rows(doc) if r["track"] == "video" and r["item"].get("enabled", True)),
                  key=lambda r: r["start"])


def arrange(doc, edit):
    videos = video_rows(doc)
    cursor = 0
    if edit["op"] == "reorder":
        keys = [r["key"] for r in videos]
        i, j = keys.index(edit["target"]), keys.index(edit["to"])
        lo, hi = sorted((i, j))
        videos = videos[lo:hi+1]
        if any(a["end"] != b["start"] for a, b in zip(videos, videos[1:])):
            raise ValueError("只能直接换序连续镜头")
        cursor = videos[0]["start"]
        videos.insert(j-lo, videos.pop(i-lo))
    if not videos:
        raise ValueError("没有可排列的主画面")
    for r in videos:
        end = round(cursor+r["end"]-r["start"], 9)
        bounds(r, cursor, end, move=True)
        cursor = end


def asset_for(doc, key):
    ids = [k for k, x in doc["assets"].items() if x["type"] == "video" and (k == key or x.get("sourceKey") == key)]
    if not key or len(ids) != 1:
        raise ValueError("请指定本版本中唯一的已登记视频素材 ID 或 sourceKey")
    return ids[0]


def change(doc, e):
    op = e["op"]
    if op not in COMMANDS or e.keys()-{"op", *COMMANDS[op].split()}:
        raise ValueError(f"命令或字段不支持 {op}，可用字段 {COMMANDS.get(op)}")
    meta = doc["meta"]
    fps, duration = meta["fps"], meta["duration"]
    main = doc["compositions"]["main"]
    layers = main["layers"]
    if op == "patch":
        return apply_patch(doc, e["operations"])
    if op in ("reorder", "pack"):
        arrange(doc, e)
        return doc
    if op in ("insert", "append"):
        asset_id = asset_for(doc, e["asset"])
        source = number(e.get("sourceIn", 0))
        length = int((number(e["sourceOut"])-source)*fps+1e-7)/fps
        start = duration if op == "append" else snap(e["start"], fps)
        end = round(start+length, 9)
        if op == "append":
            meta["duration"] = main["duration"] = end
        layers.append({"id": e.get("id", uuid4().hex), "type": "video", "group": "新增镜头",
                       "assetId": asset_id, "name": asset_id, "mediaStart": source, "fit": "cover",
                       "in": start, "out": end})
        return doc
    if op == "effect":
        item = {k: v for k, v in e.items() if k != "op"}
        item.setdefault("id", uuid4().hex)
        if item["kind"] == "neural":
            item["settings"] = {**DEFAULT_AI, **item.get("settings", {})}
        item["start"] = snap(item["start"], fps)
        existing = doc.setdefault("adjustments", [])
        next_start = min((x["start"] for x in existing if x["kind"] == item["kind"]
                          and x["start"] > item["start"]), default=duration)
        item["end"] = snap(item["end"], fps) if "end" in item else next_start
        existing.append(item)
        return doc
    if op == "setMeta":
        if not isinstance(e.get("values"), dict) or not e["values"]:
            raise ValueError("setMeta 需要非空 values 对象")
        merge(meta, e["values"])
        if "duration" in e["values"]:
            main["duration"] = meta["duration"]
        return doc
    if op == "addLayer":
        if not isinstance(e.get("layer"), dict):
            raise ValueError("addLayer 需要 layer 对象")
        layer = deepcopy(e["layer"])
        layer.setdefault("id", uuid4().hex)
        if not isinstance(layer["id"], str) or not layer["id"].strip():
            raise ValueError("layer.id 需要非空字符串")
        if any(item.get("id") == layer["id"] for item in layers):
            raise ValueError(f"重复的图层 ID: {layer['id']}")
        if "index" in e:
            if type(e["index"]) is not int:
                raise ValueError("index 需要整数")
            layers.insert(max(0, min(len(layers), e["index"])), layer)
        else:
            layers.append(layer)
        return doc
    if op == "addAudio":
        if not isinstance(e.get("track"), dict):
            raise ValueError("addAudio 需要 track 对象")
        tr = deepcopy(e["track"])
        tr.setdefault("id", uuid4().hex)
        if not isinstance(tr["id"], str) or not tr["id"].strip():
            raise ValueError("track.id 需要非空字符串")
        tracks = doc.setdefault("audio", {}).setdefault("tracks", [])
        if any(item.get("id") == tr["id"] for item in tracks):
            raise ValueError(f"重复的音轨 ID: {tr['id']}")
        if "index" in e:
            if type(e["index"]) is not int:
                raise ValueError("index 需要整数")
            tracks.insert(max(0, min(len(tracks), e["index"])), tr)
        else:
            tracks.append(tr)
        return doc
    if e["target"] is None:
        raise ValueError("编辑需要明确指定 target")
    selected = select(doc, e["target"])
    if not selected or (len(selected) > 1 and op not in ("set", "copyGrade", "delete", "left", "right", "split", "shift")):
        raise ValueError("请选择有效目标，位移、变速、替换等操作每次指定一个片段")
    if len(selected) > 1 and "id" in e:
        raise ValueError("多选分割时请让系统分配新 ID")
    if "at" in e:
        at = snap(e["at"], fps)
    changed = False
    for row in reversed(selected):
        x, i = row["item"], row["index"]
        a, b = row["start"], row["end"]
        kind = row["key"].split(":")[0]
        items = layers if kind == "layer" else doc["audio"]["tracks"] if kind == "audio" else doc["adjustments"]
        if op in ("speed", "replace", "roll") and row["track"] != "video":
            raise ValueError("操作需要视频层")
        if op == "set":
            if "id" in e["values"]:
                raise ValueError("请保留稳定 ID")
            merge(x, e["values"])
        elif op == "copyGrade":
            source, = select(doc, e["from"])
            if source["item"].get("type") not in GRADE_TYPES or x.get("type") not in GRADE_TYPES:
                raise ValueError("仅视频、图片和预合成片段可复制调色")
            x["grade"] = deepcopy(source["item"].get("grade") or {})
        elif op == "delete":
            items.pop(i)
        elif op in ("split", "left", "right"):
            if "at" not in e:
                raise ValueError("请提供剪点 at")
            if not a < at < b:
                if x.get("syncLayerId") and ((op == "left" and at == a) or (op == "right" and at == b)):
                    changed = True  # A previous picture trim already moved this bound edge.
                continue
            if op == "split":
                if x.get("syncLayerId") or (row["track"] == "video" and any(
                        t.get("syncLayerId") == x["id"] for t in doc.get("audio", {}).get("tracks", []))):
                    raise ValueError("分割前请用 syncAudio 解除绑定，再分别绑定分割后的同期声")
                part = {**row, "item": deepcopy(x)}
                part["item"]["id"] = e.get("id", ("caption-" if row["track"] == "caption" else "")+uuid4().hex)
                bounds(part, at, b)
                items.insert(i+1, part["item"])
            bounds(row, at if op == "left" else a, b if op == "left" else at, doc=doc)
        elif op == "trim":
            bounds(row, snap(e.get("start", a), fps), snap(e.get("end", b), fps), doc=doc)
        elif op == "move":
            start = snap(e["start"], fps)
            bounds(row, start, round(start+b-a, 9), move=True)
        elif op == "clone":
            copy_item = deepcopy(x)
            new_id = e.get("id") or (("caption-" if row["track"] == "caption" else "") + uuid4().hex)
            if not isinstance(new_id, str) or not new_id.strip():
                raise ValueError("clone.id 需要非空字符串")
            if any(item.get("id") == new_id for item in items):
                raise ValueError(f"重复的时间轴 ID: {new_id}")
            copy_item["id"] = new_id
            if "delta" in e:
                delta = number(e["delta"])
                new_start = snap(a + delta, fps)
                new_end = round(new_start + (b - a), 9)
                bounds({**row, "item": copy_item}, new_start, new_end, move=True)
            if "values" in e:
                if not isinstance(e["values"], dict):
                    raise ValueError("clone.values 需要对象")
                if "id" in e["values"]:
                    raise ValueError("请通过 clone.id 指定新 ID")
                merge(copy_item, e["values"])
            if "index" in e:
                if type(e["index"]) is not int:
                    raise ValueError("index 需要整数")
                items.insert(max(0, min(len(items), e["index"])), copy_item)
            else:
                items.insert(i + 1, copy_item)
        elif op == "shift":
            if "delta" not in e:
                raise ValueError("请提供偏移秒数 delta")
            delta = number(e["delta"])
            start = snap(a+delta, fps)
            bounds(row, start, round(start+b-a, 9), move=True)
        elif op == "roll":
            other = next((v for v in video_rows(doc) if v["start"] == b), None)
            if not other or "at" not in e:
                raise ValueError("请指定前镜头和相邻剪点的新位置 at")
            bounds(row, a, at, doc=doc)
            bounds(other, at, other["end"], doc=doc)
        elif op == "speed":
            speed(x, e, fps, duration)
            audio_edits.follow_speed(doc, x)
        elif op == "replace":
            x["assetId"] = asset_for(doc, e["asset"])
            if not e.get("inherit", True):
                for k in ("baseMatrix", "transform", "grade", "finishMix", "masks", "effects", "blend",
                          "timeRemap", "loop", "playbackRate", "reverseTrim"):
                    x.pop(k, None)
                x["fit"] = "cover"
            _, points = read_speed(x)
            timed(x, a, b, number(e.get("sourceIn", 0)), points)
        changed = True
    if not changed:
        raise ValueError("播放头未处于所选片段内部")
    return doc


def compile_edits(original, edits, *, bin_assets=None, root=None):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 128:
        raise ValueError("需要 1–128 个剪辑操作")
    doc = deepcopy(original)
    sample_budget = 100000
    for n, edit in enumerate(edits):
        try:
            if edit.get("op") in story.COMMANDS:
                story.apply(doc, edit)
                continue
            if edit.get("op") in visual_edits.COMMANDS:
                visual_edits.change(doc, edit, root=root)
                continue
            if edit.get("op") in audio_edits.COMMANDS:
                audio_edits.apply(doc, edit, root=root)
                continue
            if edit.get("op") in source_cues.COMMANDS:
                source_cues.apply(doc,edit,root=root)
                continue
            if edit.get("op") in motion_edits.COMMANDS:
                if edit.keys()-{"op", *COMMANDS[edit["op"]].split()} or not edit.get("target"):
                    raise ValueError(f"需要明确目标，允许字段 {COMMANDS[edit['op']]}")
                ref = edit.get("reference")
                snapshot = None
                if ref is not None:
                    if not isinstance(ref, dict) or not isinstance(ref.get("target"), str):
                        raise ValueError("reference 需要单个图层稳定 ID 和 path")
                    if ref["target"].startswith("audio:"):
                        from .rhythm import analyze
                        snapshot = analyze(doc, root, ref, snapshot=True)
                    else:
                        snapshot = motion_edits.snapshot(select(doc, ref["target"])[0], ref)
                sample_budget = motion_edits.apply_motion(
                    select(doc, edit["target"]), edit, doc["meta"]["fps"], sample_budget, snapshot)
                continue
            if bin_assets and edit.get("op") in ("replace", "append", "insert"):
                key = edit.get("asset")
                if key in bin_assets and key not in doc.get("assets", {}):
                    doc.setdefault("assets", {})[key] = bin_assets[key]
            doc = change(doc, edit)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError) as err:
            raise ValueError(f"第 {n+1} 项剪辑失败 {err}") from err
    source_cues.refresh(doc,original)
    validated = Project.model_validate(doc)
    visual_edits.validate_sources(validated, root)
    before = {r["key"]: r for r in rows(original)}
    after = {r["key"]: r for r in rows(doc)}
    if len(after) != len(list(rows(doc))):
        raise ValueError("重复的时间轴 ID")
    touched = [k for k, r in after.items() if k not in before or r["item"] != before[k]["item"]]
    removed = [k for k in before if k not in after]
    for key in touched:
        r = after[key]
        x = r["item"]
        if r["track"] == "neural" and x.get("enabled", True) and any(
                v["start"] < r["end"] and v["end"] > r["start"]
                and doc["assets"][v["item"]["assetId"]].get("neural") for v in video_rows(doc)):
            raise ValueError("请使用原片版本，避免重复增强")
        if r["end"] > doc["meta"]["duration"]+1e-7:
            raise ValueError(f"{key} 超过序列末尾")
        if r["track"] == "video" and not x.get("loop") and x.get("playbackRate", 1) > 0:
            limit = doc["assets"][x["assetId"]].get("duration")
            source = x.get("mediaStart", 0)
            end = source + (r["end"]-r["start"])*x.get("playbackRate", 1)
            if x.get("timeRemap"):
                end = max(k["v"] for k in x["timeRemap"]["k"])
            if limit is not None and end > limit+1e-7:
                raise ValueError(f"{key} 原片余量不足")
    retimed = {key for key in touched if after[key]["track"] == "video" and
               (key not in before or any(after[key][k] != before[key][k] for k in ("start", "end")))}
    if retimed or any(e["op"] in ("speed", "trim", "move", "roll", "insert", "reorder", "pack", "shift", "addLayer", "clone") for e in edits):
        videos = video_rows(doc)
        for a, b in zip(videos, videos[1:]):
            if a["end"] > b["start"]+1e-7 and (a["key"] in touched or b["key"] in touched):
                raise ValueError("主画面重叠，请先腾出空位或使用 roll、reorder")
    operations = []
    for k in sorted(original.keys() | doc.keys()):
        if k not in doc:
            operations.append(dict(op="remove", path="/"+k))
        elif k not in original or doc[k] != original[k]:
            operations.append(dict(op="add" if k not in original else "replace", path="/"+k, value=doc[k]))
    return doc, operations, touched, removed

