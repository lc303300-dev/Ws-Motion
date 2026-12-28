"""Version-local, reproducible lineage and source evidence. Never guess from filenames."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import math
import re

import av
import numpy as np
from PIL import Image

from motionforge.io import file_version, regular_file
from motionforge.workspace import project_data
from .project import dump, token

PROFILE = "evidence_v1"


def inputs(spec, key, tasks, family):
    """Only local video/audio assets registered in this version."""
    paths = {}
    for name, asset in project_data("assets", spec, key, tasks).items():
        if asset.get("type") not in ("video","audio"):
            continue
        src = Path(asset["src"])
        if src.anchor or ".." in src.parts or ":" in str(src):
            continue
        path = spec.parent / src
        try:
            if path.resolve() == path and regular_file(path.lstat()):
                paths[token("a", token("w",family), name)] = path
        except (OSError, RuntimeError):
            continue
    return paths


def stamps(paths):
    return {a:file_version(p.stat()) for a,p in paths.items()}


def video_signature(path):
    """Hash codec configuration and every packet in decode order, excluding timing and audio."""
    with path.open("rb") as stream, av.open(stream, format="mov", options={"enable_drefs":"0"}) as f:
        if len(f.streams.video) != 1:
            raise ValueError("expected one video")
        v = f.streams.video[0]
        ctx = v.codec_context
        h = sha256(dump(["video_packets_v1",ctx.name,v.width,v.height]))
        def feed(data):
            h.update(len(data).to_bytes(8, "big"))
            h.update(data)
        feed(ctx.extradata or b"")
        count = 0
        for p in f.demux(v):
            if p.size:
                if p.is_corrupt:
                    raise ValueError("corrupt packet")
                feed(bytes(p))
                count += 1
        if not count or (v.frames and count != v.frames):
            raise ValueError("incomplete video stream")
    return h.hexdigest()


def links(snap, pro, signatures):
    assets = {a.id:a for a in snap.assets}
    prompted = {r.take for r in pro.prompts if r.purpose=="picture"}
    takes = {t.id:t.asset for s in snap.shots for t in s.takes if t.id in prompted and t.asset}
    groups = defaultdict(set)
    for aid, signature in signatures.items():
        groups[signature].add(aid)
    rows = []
    for p in snap.placements:
        if not p.enabled or assets[p.asset].kind != "video":
            continue
        chain = [p.asset]
        while assets[chain[-1]].source:
            chain.append(assets[chain[-1]].source)
        related = set(chain)
        for a in chain:
            if a in signatures:
                related.update(groups[signatures[a]])
        matches = sorted(t for t, a in takes.items() if a in related)
        if not matches:
            method = "unresolved"
        elif len(matches)>1:
            method = "ambiguous"
        elif takes[matches[0]] == p.asset:
            method = "direct"
        elif takes[matches[0]] in chain:
            method = "declared_source"
        else:
            method = "video_packets"
        sample = takes[matches[0]] if len(matches)==1 else chain[-1]
        rows.append(dict(placement=p.id, frames=list(p.frames), chain=chain, source_sample=sample,
                         aliases=sorted(related.difference(chain)), method=method, takes=matches))
    return rows


def source_grid(path):
    """Small source storyboard with measured relative PTS. No padding with repeated cells."""
    with path.open("rb") as source, av.open(source,format="mov",options={"enable_drefs":"0"}) as c:
        stream = c.streams.video[0]
        if not stream.frames or len(c.streams.video)!=1:
            raise ValueError("unknown frame count")
        stream.codec_context.thread_count = 2
        count = min(9, stream.frames)
        indices = set(round(i*(stream.frames-1)/max(count-1,1)) for i in range(count))
        w, h = stream.width, stream.height
        scale = min(1,384/max(w,h))
        tw, th = max(1, round(w*scale)), max(1, round(h*scale))
        cols = 3 if count%3==0 else count
        grid = Image.new("RGB", (tw*cols, th*(count//cols)))
        ticks = []
        for i,frame in enumerate(c.decode(stream)):
            if i not in indices:
                continue
            if frame.pts is None or frame.rotation or frame.color_trc in (16,18):
                raise ValueError("unsupported sample")
            if not ticks:
                start = frame.pts*frame.time_base
            t = round((frame.pts*frame.time_base-start)*1000000)
            if ticks and t <= ticks[-1]:
                raise ValueError("bad frame times")
            pos = len(ticks)
            grid.paste(frame.reformat(tw,th,format="rgb24").to_image(), ((pos%cols)*tw,(pos//cols)*th))
            ticks.append(t)
        if len(ticks)!=count:
            raise ValueError("short source")
    data = BytesIO()
    grid.save(data,format="WEBP",quality=75)
    return dict(ticks_us=ticks, layout=[count//cols,cols], size=list(grid.size)), data.getvalue()


def envelope(path, stop):
    """Quantized mono RMS at 50ms. No samples, pitch, words or musical material stored."""
    if not 0 < stop <= 3600:
        raise ValueError("outside sample window")
    with path.open("rb") as source, av.open(source,options={"protocol_whitelist":"file,pipe","enable_drefs":"0"}) as c:
        if c.format.name not in ("mov,mp4,m4a,3gp,3g2,mj2","mp3","wav","flac","ogg","aac","matroska,webm"):
            raise ValueError("unsupported source")
        if not c.streams.audio:
            raise ValueError("no audio")
        conv = av.AudioResampler(format="flt",layout="mono",rate=8000)
        result = []
        tail = np.empty(0,dtype=np.float32)
        def consume(frame):
            nonlocal tail
            for block in conv.resample(frame):
                buf = np.concatenate((tail,block.to_ndarray().ravel()))
                n = len(buf)//400
                if n:
                    rms2 = np.mean(buf[:n*400].reshape(n,400)**2,axis=1)
                    result.extend(np.rint(10*np.log10(np.maximum(rms2,1e-9))).astype(int).tolist())
                tail = buf[n*400:]
        for f in c.decode(audio=0):
            consume(f)
            if len(result)>=math.ceil(stop*20):
                break
        consume(None)
        if tail.size:
            result.append(round(10*math.log10(max(1e-9,float(np.mean(tail**2))))))
        return result[:math.ceil(stop*20)]


def audio_data(snap, details, paths, rows):
    tracks = details["audio"]
    fps = snap.fps[0]/snap.fps[1]
    offsets = []
    fx = [t.get("start",0) for t in tracks if t["enabled"] and t["group"]=="SFX"]
    for row in rows:
        start = row["frames"][0]
        offset = min((round(t*fps)-start for t in fx), key=abs, default=None)
        offsets.append(dict(placement=row["placement"], nearest_sfx_frames=offset))
    ends = defaultdict(float)
    for tr in tracks:
        if tr["enabled"]:
            a = tr["asset"]
            ends[a] = max(ends[a], tr.get("mediaStart",0)+tr.get("dur",0))
    cache, events = {}, []
    for index,tr in enumerate(tracks):
        if not tr["enabled"]:
            continue
        aid = tr["asset"]
        row = dict(track=index, asset=aid, rms_dbfs=None)
        if aid in paths:
            if aid not in cache:
                try:
                    cache[aid] = envelope(paths[aid],ends[aid])
                except (ValueError,OSError,RuntimeError,OverflowError):
                    cache[aid] = []
            start = tr.get("mediaStart",0)
            row["rms_dbfs"] = cache[aid][math.floor(20*start):math.ceil(20*(start+tr.get("dur",0)))] or None
        events.append(row)
    return dict(window_ms=50, events=events, offsets=offsets)


def counts(e):
    rows = e["links"]
    return dict(videoPlacements=len(rows), traced=sum(len(r["takes"])==1 for r in rows),
                uniqueTakes=len({r["takes"][0] for r in rows if len(r["takes"])==1}),
                ambiguous=sum(len(r["takes"])>1 for r in rows),
                unresolved=sum(not r["takes"] for r in rows), grids=len(e["grids"]),
                audioMeasured=sum(bool(t["rms_dbfs"]) for t in e["audio"]["events"]),
                outcome=e["outcome"]["state"])


def build(snap, pro, detail, paths, outcome):
    videos = {a.id for a in snap.assets if a.kind=="video"}
    signatures, cache = {}, {}
    for a in sorted(videos & paths.keys()):
        path = paths[a]
        if path.suffix.lower() not in (".mov",".mp4",".m4v"):
            continue
        if path not in cache:
            try:
                cache[path] = video_signature(path)
            except (ValueError,OSError,RuntimeError):
                cache[path] = None
        if cache[path]:
            signatures[a] = cache[path]
    rows = links(snap,pro,signatures)
    grids, blobs, missing = [], {}, []
    # Only the traceable source of a timeline occurrence. Never unrelated alternatives.
    for aid in sorted({r["source_sample"] for r in rows}):
        if aid not in signatures:
            missing.append(aid)
            continue
        try:
            info, blob = source_grid(paths[aid])
        except (ValueError,OSError,RuntimeError):
            missing.append(aid)
            continue
        grids.append(dict(asset=aid, **info))
        blobs["sources/"+aid+".webp"] = blob
    obj = dict(profile=PROFILE, snapshot=snap.snapshot, packets=signatures,
               unmeasured_videos=sorted(videos-signatures.keys()), links=rows, grids=grids,
               missing_grids=missing, audio=audio_data(snap,detail,paths,rows), outcome=outcome)
    return obj, blobs


def validate(e, snap, pro, detail, z):
    videos = {a.id for a in snap.assets if a.kind=="video"}
    sig = e["packets"]
    if (e["profile"]!=PROFILE or e["snapshot"]!=snap.snapshot or not sig.keys() <= videos
            or any(not re.fullmatch("[0-9a-f]{64}",v) for v in sig.values())
            or e["unmeasured_videos"]!=sorted(videos-sig.keys())):
        raise ValueError("invalid evidence scope")
    expected = links(snap,pro,sig)
    if expected!=e["links"]:
        raise ValueError("inconsistent lineage")
    targets = {r["source_sample"] for r in expected}
    names = set()
    for item in e["grids"]:
        a = item["asset"]
        if a not in targets or a not in sig:
            raise ValueError("unexpected grid")
        targets.remove(a)
        name = "sources/"+a+".webp"
        names.add(name)
        times = item["ticks_us"]
        r,c = item["layout"]
        if (type(r)!=int or type(c)!=int or r<1 or c<1 or r*c!=len(times)
                or not 1<=len(times)<=9 or any(type(t)!=int for t in times)
                or times!=sorted(set(times)) or times[0]!=0
                or z.getinfo(name).file_size>8*1024**2):
            raise ValueError("invalid grid index")
        with Image.open(BytesIO(z.read(name)),formats=["WEBP"]) as image:
            if list(image.size)!=item["size"] or max(image.size)>3456 or image.width%c or image.height%r:
                raise ValueError("invalid grid size")
            image.load()
    if sorted(targets)!=e["missing_grids"]:
        raise ValueError("invalid missing grid list")
    reference = audio_data(snap,detail,{},expected)
    audio = e["audio"]
    if len(reference["events"])!=len(audio["events"]):
        raise ValueError("invalid track count")
    for ref,event in zip(reference["events"],audio["events"]):
        levels = event["rms_dbfs"]
        if levels is not None and (not levels or any(type(x)!=int or not -90<=x<=90 for x in levels)):
            raise ValueError("invalid audio envelope")
        ref["rms_dbfs"] = levels
    if reference!=audio:
        raise ValueError("invalid audio references")
    outcome = e["outcome"]
    if outcome != decision(outcome["state"],outcome.get("evidence_id")):
        raise ValueError("invalid outcome")
    return names


def decision(state="unknown", evidence_id=None):
    if state=="unknown" and evidence_id is None:
        return dict(state=state)
    if state not in ("internal_pass","approved","rejected","published") or not evidence_id or not re.fullmatch("[a-z][a-z0-9_]{1,47}",evidence_id):
        raise ValueError("验收状态须配套证据编号，使用小写英文开头的 2–48 位字母、数字或下划线")
    return dict(state=state, evidence_id=evidence_id, origin="declared")
