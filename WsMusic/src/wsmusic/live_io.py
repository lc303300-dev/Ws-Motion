"""WsMusicOSC protocol 2 client-side Set snapshot and real-time Live print."""
from pathlib import Path
import hashlib
import time
import wave

import numpy as np
from scipy.signal import correlate, resample_poly
from scipy.io import wavfile

from .score import save

RUNS = Path(__file__).resolve().parents[2] / "runs"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(client, target, prefix):
    state = client.call("status")
    if state["playing"] or state["path"] != ("" if target == "scratch" else target):
        raise ValueError("Stop playback and check the active Set")
    if not prefix.startswith("WSM:") or len(prefix) <= 4:
        raise ValueError("Specify a project-specific WSM: prefix")
    tracks = []
    for row in state["tracks"]:
        if not row["name"].startswith(prefix):
            if not row["mute"] and (row["session"] or row["arrangement"] or row["devices"]):
                raise ValueError("Unrelated active material in Set")
            continue
        if len(row["arrangement"]) != 1 or row["devices"]:
            raise ValueError("Only one clip per track, no devices, is supported")
        name, start, beats = row["arrangement"][0]
        if start != 0 or beats <= 0 or (tracks and abs(beats - tracks[0]["beats"]) > .001):
            raise ValueError("Expected equal-length tracks starting at beat zero")
        detail = client.call("inspect", track=row["id"])
        track = dict(name=row["name"], clip=name, beats=beats, mute=row["mute"],
                     volume=detail["volume"], pan=detail["pan"], index=row["id"])
        payload, = detail["arrangement"]
        if row["midi"]:
            if not row["mute"]:
                raise ValueError("MIDI guide tracks must be muted")
            track["notes"] = payload
        else:
            path = Path(payload[0]).resolve(strict=True)
            if payload[1] or not path.is_relative_to(RUNS.resolve()) or row["session"]:
                raise ValueError("Expected unwarped arrangement WAVs under runs/")
            with wave.open(str(path)) as stream:
                seconds = stream.getnframes() / stream.getframerate()
                if stream.getnchannels() != 2 or abs(seconds - beats * 60 / state["tempo"]) > .0001:
                    raise ValueError("Expected full length stereo sources")
            track.update(file=str(path), sha256=digest(path))
        tracks.append(track)
    if not any(not t["mute"] for t in tracks):
        raise ValueError("No active audio tracks")
    return dict(version=state["version"], patch=state["patch"], tempo=state["tempo"],
                beats=tracks[0]["beats"], prefix=prefix, tracks=tracks)


def locate(audio, rate, rows, frames):
    """Estimate transport latency from separate source fingerprints. Never sum sources."""
    from math import gcd
    if len(audio) < frames or not np.isfinite(audio).all() or not np.any(audio):
        raise ValueError("No valid Live audio. Check Windows shared audio output")
    # Independent head/middle/tail checks catch dropped buffers or time stretch.
    candidates = [[], [], []]
    for tr in rows:
        if tr["mute"]:
            continue
        sr, x = wavfile.read(tr["file"])
        f = gcd(rate, sr)
        x = resample_poly(x.astype(float).mean(axis=1), rate // f, sr // f)
        for j, span in enumerate(np.array_split(np.arange(min(len(x), frames)), 3)):
            i, end = span[0], span[-1] + 1
            ref = x[i:end]
            if not np.any(ref):
                continue
            region = audio[i:len(audio)-frames+end].mean(axis=1).astype(float)
            cc = correlate(region, ref, mode="valid", method="fft")
            k = int(cc.argmax())
            scale = np.linalg.norm(ref) * np.linalg.norm(region[k:k+len(ref)])
            if scale:
                candidates[j].append((float(cc[k]/scale), k, tr["name"]))
    anchors = [max(a) for a in candidates if a]
    offsets = [k for corr, k, _ in anchors if corr >= .17]
    if len(offsets) != 3 or max(offsets)-min(offsets) > round(.001 * rate):
        raise ValueError(f"No stable host alignment: {anchors}")
    return sorted(offsets)[1], anchors


def pcm24(path, audio, rate):
    if np.max(np.abs(audio)) >= 1 or not np.isfinite(audio).all():
        raise ValueError("Live print is clipped or nonfinite")
    data = np.minimum(np.rint(audio.astype(float) * 8388608), 8388607).astype("<i4")
    with wave.open(str(path), "wb") as w:
        w.setparams((2, 3, rate, 0, "NONE", "not compressed"))
        w.writeframes(data.view("u1").reshape(-1, 4)[:, :3].tobytes())


def record(client, target, info, rate):
    from .wasapi import live_pid, process_audio
    pid = live_pid()
    duration = info["beats"] * 60 / info["tempo"]
    if not 1 <= duration <= 300:
        raise ValueError("Expected 1 to 300 seconds")
    chunks, glitches = [], []
    frames = 0

    def collect(seconds):
        nonlocal frames
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            for block, flags in drain():
                if flags & 1:
                    glitches.append(frames)
                chunks.append(block)
                frames += len(block) // 8
            time.sleep(.004)

    with process_audio(pid, rate) as drain:
        collect(.36)
        if live_pid() != pid or client.call("status")["playing"]:
            raise RuntimeError("Live changed during setup")
        client.call("start", target=target, beat=0)
        try:
            collect(duration + .32)
        finally:
            client.call("stop", target=target)
        collect(.35)
    if snapshot(client, target, info["prefix"]) != info:
        raise ValueError("Set changed while printing")
    raw = np.frombuffer(b"".join(chunks), dtype="<f4").reshape(-1, 2)
    count = round(duration * rate)
    offset, anchors = locate(raw, rate, info["tracks"], count)
    if any(offset < pos < offset + count for pos in glitches):
        raise RuntimeError(f"Discontinuities during Live print: {glitches}")
    audio = raw[offset:offset+count]
    return audio, dict(engine="Live real-time / Windows process loopback", pid=pid,
                       rate=rate, frames=count, capturedFrames=frames, startFrame=offset,
                       anchors=anchors, discontinuitiesInRange=0, peak=float(np.max(abs(audio))))


def run(client, target, args):
    if not (RUNS.parent.parent / ".motionforge/apps/ableton").is_file():
        raise ValueError("Enable Ableton in Studio settings")
    dest = args.out.resolve()
    if dest.exists() or not dest.is_relative_to(RUNS.resolve()):
        raise ValueError("Specify a new subdirectory of WsMusic/runs")
    data = snapshot(client, target, args.prefix)
    if args.live == "export":
        audio, report = record(client, target, data, args.rate)
        dest.mkdir(parents=True)
        output = dest / "Live.wav"
        pcm24(output, audio, args.rate)
    else:
        from .live_set import write_set
        dest.mkdir(parents=True)
        output = write_set(data, dest)
        report = dict(engine="WsMusicOSC arrangement snapshot", nativeSave=False)
    report.update(file=str(output), sha256=digest(output))
    save(dest / "session.json", data)
    save(dest / "report.json", report)
    return report
