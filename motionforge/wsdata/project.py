"""Project-side projection. No free text, original filenames, or media decoding."""
import hashlib
import json
import re
from fractions import Fraction

from motionforge.core.timebase import frame_count
from motionforge.workspace import project_data
from .contract import parse_snapshot

EXTRACTOR = "studio_v1"


def dump(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def token(prefix, *parts):
    return prefix + "_" + hashlib.sha256(dump(parts)).hexdigest()[:32]


def numeric(value):
    """Only numeric scalar/vector channels and the playback keys. Omit recipes."""
    if type(value) in (int, float):
        return value
    if isinstance(value, list) and all(type(x) in (int, float) for x in value):
        return value
    if isinstance(value, dict) and value.get("k"):
        keys = []
        for key in value["k"]:
            v = numeric(key["v"])
            if v is None:
                return None
            ease = key.get("ease", "linear")
            if not re.fullmatch(r"(?:linear|hold|ease(?:-in-out|-in|-out)?|(?:elastic|cubic|bounce|loop)(?:\([0-9.,+ eE-]*\))?)", ease):
                ease = "unknown"
            keys.append([float(key["t"]), v, ease])
        return {"keys": keys, "loop": value.get("loop") if value.get("loop") in ("pingpong", "repeat") else None}
    return None


def channels(row, names):
    return {name: val for name in names.split() if (val := numeric(row.get(name))) is not None}


def scene_data(scene):
    from motionforge.schema.scene3d import Scene3D

    def track(obj, fields):
        return dict(channels(obj, fields),
                    keys=[dict(channels(key, "t "+fields), ease=key["ease"]) for key in obj.get("keys", [])])

    # Validating before projection also constrains colors, easing and object kinds.
    data = Scene3D.model_validate(scene).model_dump(mode="json")
    return dict(start=data["start"], duration=data["duration"], lighting=data["lighting"],
                camera=track(data["camera"], "yaw pitch distance fov target orbit"),
                objects=[dict(track(o, "position rotation scale metalness roughness spin"),
                              visible=o["visible"], kind=o["kind"], color=o["color"])
                         for o in data["objects"]])


def project_snapshot(spec, key, tasks, root, version_digest, movie_digest=None, media=None):
    def view(area):
        return project_data(area, spec, key, tasks)

    meta = view("overview")["meta"]
    fps = Fraction(str(meta["fps"])).limit_denominator(100000)
    duration = meta["duration"]
    frames = frame_count(duration, float(fps))
    canvas = meta["renderCanvas"]
    work, variant = token("w", root), token("v", key)
    snapshot = token("s", variant, version_digest)
    gaps = {"outcome": "unknown", "history": "unknown", "source_media": "not_retained",
            "audio_media": "not_retained", "free_text": "not_retained"}
    assets, shots, placements, facts = [], [], [], []
    details = {"profile": "parameters_v1", "snapshot": snapshot, "compositions": [], "audio": []}
    details["three"] = [scene_data(scene) for scene in view("three").values()]
    def fact(target, domain, name, value, unit="count"):
        facts.append(dict(target=target, domain=domain, key=name, value=value, unit=unit,
                          method=EXTRACTOR, origin="observed"))

    original = view("assets")
    ids = {a: token("a", work, a) for a in original}
    for name, a in original.items():
        row = dict(id=ids[name], kind=a["type"])
        if a.get("neural"):
            source = ids.get(a["neural"]["sourceId"])
            if source:
                row.update(source=source, operation="neural")
            else:
                gaps["lineage"] = "missing_source"
        if a["type"] in ("video", "audio"):
            # Project seconds, not an inference of native PTS or source fps.
            row["time_base"] = [1, 1_000_000]
            if a.get("duration"):
                row["duration_ticks"] = max(1, round(a["duration"] * 1e6))
        assets.append(row)

    links = {}
    for shot in view("story").values():
        qid = token("q", work, shot["id"])
        takes = []
        for take in shot["takes"]:
            tid = token("t", qid, take["id"])
            takes.append(dict(id=tid, origin="unknown", state=take["status"],
                              asset=ids.get(take.get("assetId")),
                              references=[ids[r["assetId"]] for r in take["refs"]]))
            for field in ("prompt", "model"):
                if take.get(field):
                    fact(tid, "generation", "has_" + field, True, "bool")
        chosen = shot.get("selected")
        shots.append(dict(id=qid, origin="unknown", set_complete=None, takes=takes,
                          selected=token("t", qid, chosen) if chosen else None))
        if shot.get("layerId"):
            links.setdefault(shot["layerId"], []).append(qid)
        if shot.get("beats"):
            fact(qid, "story", "beat_count", len(shot["beats"]))
            seconds = [b.get("seconds") for b in shot["beats"]]
            if all(t is not None for t in seconds):
                fact(qid, "story", "planned_beats", seconds, "second")
    # Workspace story view can synthesize candidates from timeline layers.
    if shots:
        gaps["candidate_origin"] = "unknown"
    for comp_id, comp in view("motion").items():
        cid = token("c", work, comp_id)
        rows = []
        details["compositions"].append(dict(id=cid, main=comp_id == "main", layers=rows))
        for layer_id, layer in comp["layers"].items():
            if layer["type"] not in ("null", "solid", "image", "video", "shape", "text", "precomp"):
                raise ValueError("无法归档未知图层类型")
            pid = token("p", cid, layer_id)
            start, end = layer.get("in", 0), layer.get("out") or comp.get("duration") or duration
            row = dict(id=pid, type=layer["type"], seconds=[float(start), float(end)],
                       enabled=bool(layer.get("enabled", True)),
                       transform=channels(layer.get("transform", {}), "x y anchor scale rotation skew opacity"),
                       params=channels(layer, "mediaStart playbackRate reverseTrim timeRemap width height fontSize fontWeight letterSpacing lineHeight"),
                       grade=channels(layer.get("grade") or {}, "exposure contrast saturation temperature tint highlights shadows"))
            rows.append(row)
            if layer.get("effects"):
                row["effects"] = [
                    dict(type=effect["type"], **channels(effect,
                        "opacity angle distance blur radius start end hue saturation"))
                    for effect in layer["effects"]
                    if effect["type"] in ("blur","drop_shadow","shadow","glow","tint","ramp","hue_saturation")]
            if layer.get("masks"):
                row["mask_count"] = len(layer["masks"])
            if layer.get("parent"):
                row["parent"] = token("p", cid, layer["parent"])
            if layer.get("compId"):
                row["child"] = token("c", work, layer["compId"])
            if not layer.get("assetId"):
                continue
            aid = ids[layer["assetId"]]
            row["asset"] = aid
            if comp_id != "main":
                gaps["nested_visibility"] = "unknown"
                continue
            lo = max(0, frame_count(start, float(fps)))
            hi = min(frames, frame_count(end, float(fps)))
            if hi <= lo:
                gaps["inactive_layers"] = "not_applicable"
                continue
            refs = links.get(layer_id, [])
            p = dict(id=pid, shot=refs[0] if len(refs)==1 else None, asset=aid,
                     frames=[lo, hi], enabled=row["enabled"], mapping="unknown")
            if len(refs)>1:
                gaps["ambiguous_shot"] = "unknown"
            rate = layer.get("playbackRate", 1)
            if layer["type"] == "image":
                p["mapping"] = "still"
            elif layer.get("loop"):
                p["mapping"] = "loop"
            elif not layer.get("timeRemap") and rate > 0:
                src = original[layer["assetId"]]
                a = round((layer.get("mediaStart", 0)+(lo/float(fps)-start)*rate)*1e6)
                b = round((layer.get("mediaStart", 0)+(hi/float(fps)-start)*rate)*1e6)
                if 0 <= a < b <= round((src.get("duration") or b/1e6)*1e6):
                    p.update(mapping="linear", anchors=[[lo,a],[hi,b]])
                fact(pid, "cut", "speed", rate, "ratio")
            if p["mapping"] in ("unknown", "loop"):
                gaps["source_alignment"] = "unknown"
            placements.append(p)

    for tr in view("audio").get("tracks", []):
        details["audio"].append(dict(asset=ids[tr["assetId"]], enabled=bool(tr.get("enabled", True)),
                                     group=tr.get("group") if tr.get("group") in ("BGM","SFX") else "other",
                                     **channels(tr, "start dur mediaStart gainDb fadeIn fadeOut")))
    adjustments = view("color")["adjustments"]
    details["adjustments"] = [dict(kind=x["kind"], enabled=bool(x.get("enabled",True)),
                                   **channels(x, "start end amount")) for x in adjustments
                              if x["kind"] in ("neural", "lut")]
    fact(snapshot, "audio", "track_count", len(details["audio"]))
    fact(snapshot, "color", "adjustment_count", len(adjustments))
    outputs, samples = [], []
    if media:
        oid = token("o", variant, movie_digest)
        outputs.append(dict(id=oid, link="same_version_only", state="exported"))
        samples.append(dict(id=token("m", oid, media["size"]), target=oid, role="proxy",
                            size=media["size"], audio="withheld"))
        gaps["delivery_alignment"] = "unknown"
    else:
        gaps["visual"] = "not_retained"
    doc = dict(schema_version="1.0", extractor=EXTRACTOR, scope="internal_statistics",
               work=work, variant=variant, snapshot=snapshot, parent=None, observed_by="inventory",
               fps=[fps.numerator,fps.denominator], canvas=[canvas["width"],canvas["height"]],
               frame_count=frames, assets=assets, shots=shots, placements=placements, outputs=outputs,
               samples=samples, facts=facts, gaps=gaps)
    snap = parse_snapshot(dump(doc))
    return snap, details
