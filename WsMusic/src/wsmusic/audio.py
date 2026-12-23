import json
import subprocess
import wave
import numpy as np


def run(*args):
    res = subprocess.run(
        [str(a) for a in args],
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode:
        raise ValueError(res.stderr[-1000:])
    return res


def write(path, x, rate):
    if not np.isfinite(x).all() or np.abs(x).max() >= 1:
        raise ValueError(f"Nonfinite or overloaded PCM in {path.name}")
    with wave.open(str(path), "wb") as w:
        w.setparams((2, 3, rate, 0, "NONE", ""))
        data = np.rint(x * 8388607).astype("<i4").view("u1").reshape(-1, 4)
        w.writeframes(data[:, :3].tobytes())


def decode(path, brief):
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) != (
            2,
            3,
            brief["sample_rate"],
            brief["duration_samples"],
        ):
            raise ValueError(f"Expected aligned 24-bit stereo WAV in {path}")
        frames = w.readframes(w.getnframes())
        if len(frames) != 6 * w.getnframes():
            raise ValueError(f"Truncated {path}")
        data = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        return (((data[:, 0] << 8) + (data[:, 1] << 16) + (data[:, 2] << 24)) >> 8).reshape(
            -1, 2
        ) / 8388607.0


def loud(path):
    result = run(
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-xerror",
        "-i",
        path,
        "-vn",
        "-af",
        "loudnorm=I=-16:TP=-1.3:print_format=json",
        "-f",
        "null",
        "-",
    ).stderr
    info, _ = json.JSONDecoder().raw_decode(result[result.rindex("{") :])
    return float(info["input_i"]), float(info["input_tp"])


def report(path, brief):
    x = decode(path, brief)
    lufs, tp = loud(path)
    if not np.isfinite([lufs, tp]).all():
        raise ValueError("Silent audio")
    mask = np.max(np.abs(x), axis=1) < 1e-5
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)
    quiet = [[int(a), int(b)] for a, b in edges if b - a >= brief["sample_rate"] * 0.15]
    return dict(
        decoded_samples=len(x),
        channels=x.shape[1],
        bits=24,
        rate=brief["sample_rate"],
        sample_peak_db=round(float(20 * np.log10(np.abs(x).max())), 3),
        true_peak_dbtp=tp,
        integrated_lufs=lufs,
        nonfinite=int((~np.isfinite(x)).sum()),
        silence_intervals=quiet,
        last_sample_peak=float(abs(x[-1]).max()),
        max_step=float(abs(np.diff(x, axis=0)).max()),
    )


def master(folder, mix, brief, target=-16):
    rate = brief["sample_rate"]
    write(folder / "premaster.wav", mix, rate)
    lufs, tp = loud(folder / "premaster.wav")
    gain = min(target - lufs, -1.45 - tp)
    write(folder / "master.wav", mix * 10 ** (gain / 20), rate)
    return gain


def mp3(path, out):
    run(
        "ffmpeg",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        path,
        "-codec:a",
        "libmp3lame",
        "-b:a",
        "256k",
        out,
    )
