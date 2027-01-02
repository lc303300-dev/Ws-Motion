"""Explicit stable-ID edits for dialogue ducking and picture-linked production sound."""

from bisect import bisect_right

from .cut_retime import crop_speed, number


COMMANDS = {"duckAudio": "target voices depthDb attack release hold thresholdDb bandHz",
            "syncAudio": "target layer mediaStart"}


def _clip(points, offset, length):
    """Cut a linear dB curve in its original clock, retaining both boundary values."""
    def at(t):
        i = bisect_right(points, t, key=lambda point: point[0])
        if i == 0 or i == len(points):
            return points[max(0, i-1)][1]
        (a, x), (b, y) = points[i-1], points[i]
        return x + (y-x)*(t-a)/(b-a)

    inside = [(round(t-offset, 9), v) for t, v in points
              if 0 < round(t-offset, 9) < length]
    return [dict(t=t, db=round(db, 9)) for t, db in [(0, at(offset)), *inside, (length, at(offset+length))]]


def crop_envelopes(item, offset, length):
    for holder, name in ((item, "gainEnvelope"), (item, "duckEnvelope"), (item.get("bandDuck"), "envelope")):
        if holder and holder.get(name):
            points = [(p["t"], p["db"]) for p in holder[name]]
            holder[name] = _clip(points, offset, length)


def trim_track(item, a, b, source_delta):
    origin = item.get("start", 0)
    old_end = round(origin + item["dur"], 9)
    length = round(b-a, 9)
    crop_envelopes(item, a-origin, length)
    item.update(start=a, dur=length, mediaStart=round(item.get("mediaStart", 0)+source_delta, 9),
                fadeIn=min(item.get("fadeIn", 0), length) if a == origin else 0,
                fadeOut=min(item.get("fadeOut", 0), length) if b == old_end else 0)


def linked_trim(doc, row, a, b):
    """Apply the picture source delta once even when both IDs are explicitly trimmed."""
    item = row["item"]
    is_audio = row["key"].startswith("audio:")
    if is_audio and item.get("syncLayerId"):
        layer = next((x for x in doc["compositions"]["main"]["layers"] if x["id"] == item["syncLayerId"]), None)
        if not layer:
            raise ValueError("找不到同期声绑定的画面")
        tracks = [item]
    elif row["track"] == "video":
        layer = item
        tracks = [t for t in doc.get("audio", {}).get("tracks", []) if t.get("syncLayerId") == item["id"]]
    else:
        return False
    if not tracks:
        return False
    origin = layer.get("in", 0)
    stop = layer.get("out") or doc["meta"]["duration"]
    if layer.get("timeRemap"):
        # Use the same integral and rounding as the actual picture crop.
        trimmed = dict(layer)
        crop_speed(trimmed, a, b)
        source_in = (trimmed["timeRemap"]["k"][0]["v"] if trimmed.get("timeRemap")
                     else trimmed.get("mediaStart", 0))
        delta = source_in - layer["timeRemap"]["k"][0]["v"]
    else:
        delta = (a-origin)*layer.get("playbackRate", 1)
    for track in tracks:
        start = track.get("start", 0)
        end = start + track["dur"]
        if abs(start-a) <= 1e-7 and abs(end-b) <= 1e-7:
            continue
        if abs(start-origin) > 1e-7 or abs(end-stop) > 1e-7:
            raise ValueError("同期声与画面修剪区间冲突，请只指定绑定的画面或先解除绑定")
        trim_track(track, a, b, delta)
    return is_audio


def _align(track, layer, duration):
    start = layer.get("in", 0)
    length = round((layer.get("out") or duration) - start, 9)
    if length < track["dur"]:
        crop_envelopes(track, 0, length)
        for fade in ("fadeIn", "fadeOut"):
            if track.get(fade, 0) > length:
                track[fade] = length
    track.update(start=start, dur=length, syncLayerId=layer["id"])


def follow_speed(doc, layer):
    for track in doc.get("audio", {}).get("tracks", []):
        if track.get("syncLayerId") == layer["id"]:
            _align(track, layer, doc["meta"]["duration"])


def _tracks(doc, keys):
    available = {"audio:"+t["id"]: t for t in doc.get("audio", {}).get("tracks", [])}
    if (not isinstance(keys, list) or not keys or any(not isinstance(k, str) or k not in available for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError("请明确指定项目中的 audio:稳定ID，每条音轨只能指定一次")
    return [available[k] for k in keys]


def _spectrum(samples, hop, active, histogram):
    """One vote per active 20 ms window so a loud burst cannot dominate the band."""
    import numpy as np

    frames = samples[:len(samples)//hop*hop].reshape(-1, hop, 2)
    indices = np.flatnonzero(active[:len(frames)])
    taper = np.hanning(hop)[None,:,None]
    for i in range(0,len(indices),256):
        block = frames[indices[i:i+256]]
        spectrum = np.fft.rfft((block-block.mean(axis=1,keepdims=True))*taper, axis=1)
        energy = (np.abs(spectrum)**2).sum(axis=2)
        energy[:,:3] = 0  # 50 Hz bins, excluding DC and rumble.
        energy[:,105:] = 0
        histogram += (energy/np.maximum(1e-12, energy.sum(axis=1,keepdims=True))).sum(axis=0)


def _observed_band(histogram):
    import numpy as np

    if histogram.sum() < .5:
        raise ValueError("没有足够的发声频谱，请检查人声轨或明确指定 bandHz")
    a,b = np.searchsorted(np.cumsum(histogram), histogram.sum()*np.array([.07,.93]))
    low = max(120, 50*int(a)-150)
    return [low, max(low+300, 50*int(b)+150)]


def _voice_spans(project, voice, root, start, end, threshold, histogram=None):
    import numpy as np
    from motionforge.export.audio_mix import decode_window

    # Bounded windows for long recordings. Stereo RMS retains opposite-phase channels.
    rate, hop = 12000, 240
    while start < end - 1e-7:
        stop = min(start+180, end)
        samples = decode_window(project, voice, root, start, stop, rate)
        power = np.mean(np.square(samples, dtype=np.float64), axis=1)
        bins = np.arange(0, len(power), hop)
        active = np.add.reduceat(power, bins) >= threshold * np.minimum(hop, len(power)-bins)
        if histogram is not None:
            _spectrum(samples, hop, active, histogram)
        edges = np.flatnonzero(np.diff(np.r_[False, active, False]))
        for a, b in edges.reshape(-1, 2):
            yield start + int(a)*hop/rate, min(stop, start + int(b)*hop/rate)
        start = stop


def _duck(doc, edit, root):
    backgrounds = _tracks(doc, [edit["target"]] if isinstance(edit["target"], str) else edit["target"])
    voices = _tracks(doc, edit["voices"])
    if {t["id"] for t in backgrounds} & {t["id"] for t in voices}:
        raise ValueError("背景轨和对白轨不能重复")
    if not all(t.get("enabled", True) for t in backgrounds + voices):
        raise ValueError("请指定已启用的背景轨和对白轨")
    if root is None:
        raise ValueError("分析对白需要工程目录")
    depth = number(edit.get("depthDb", 8))
    threshold = number(edit.get("thresholdDb", -42))
    attack, hold, release = (number(edit.get(k, v)) for k, v in (("attack", .08), ("hold", .12), ("release", .25)))
    if not 0 < depth <= 144 or not -144 <= threshold <= 0 or min(attack, release) < 1/48000 or hold < 0:
        raise ValueError("depthDb 需为正衰减量 0–144，thresholdDb 为 -144–0，attack/release 至少一个采样，hold 非负")
    band = edit.get("bandHz")
    histogram = None
    if band == "auto":
        import numpy as np
        histogram = np.zeros(121)
    elif "bandHz" in edit and (not isinstance(band,list) or len(band) != 2 or
                               not 120 <= number(band[0]) <= number(band[1])-300 <= 11700):
        raise ValueError("bandHz 需要 auto 或 [低频,高频]，范围 120–12000 Hz，带宽至少 300 Hz")
    from .source_cues import for_analysis
    project = for_analysis(doc)
    tracks = {t.id:t for t in project.audio.tracks}
    start = min(t.get("start", 0) for t in backgrounds)-hold-release
    end = max(t.get("start", 0)+t["dur"] for t in backgrounds)+attack
    spans = []
    for item in voices:
        tr = tracks[item["id"]]
        spans.extend(_voice_spans(project, tr, root, max(start, tr.start),
                                  min(end, tr.start+tr.dur, project.meta.duration), 10**(threshold/10), histogram))
    merged = []
    for a, b in sorted(spans):
        if merged and a-attack <= merged[-1][1]+hold+release:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    if not merged:
        return
    if histogram is not None:
        band = _observed_band(histogram)
    control = [point for a, b in merged for point in
               ((a-attack, 0), (a, -depth), (b+hold, -depth), (b+hold+release, 0))]
    for track in backgrounds:
        envelope = _clip(control, track.get("start", 0), track["dur"])
        if any(p["db"] for p in envelope):
            if band:
                track["bandDuck"] = dict(lowHz=band[0], highHz=band[1], envelope=envelope)
            else:
                track["duckEnvelope"] = envelope


def apply(doc, edit, root=None):
    op = edit["op"]
    if op not in COMMANDS or edit.keys()-{"op", *COMMANDS[op].split()}:
        raise ValueError(f"声音操作字段无效 {op}")
    if op == "duckAudio":
        _duck(doc, edit, root)
    else:
        track, = _tracks(doc, [edit["target"]])
        layer_id = edit["layer"]
        if layer_id is None:
            track.pop("syncLayerId", None)
        else:
            layer = next((l for l in doc["compositions"]["main"]["layers"] if "layer:"+l["id"] == layer_id), None)
            if not layer or layer["type"] != "video" or track["group"] != "SFX":
                raise ValueError("同期声需要明确选择 SFX 音轨和 layer:视频层")
            _align(track, layer, doc["meta"]["duration"])
        if "mediaStart" in edit:
            track["mediaStart"] = number(edit["mediaStart"])
    return doc
