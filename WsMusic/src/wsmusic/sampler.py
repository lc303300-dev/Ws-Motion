"""Multisample layers, deterministic round robins and per-note tuning."""

from fractions import Fraction
from pathlib import Path
import hashlib
import os
import warnings
import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly, butter, sosfilt
from .score import read

VERSION = "ws-sampler-1.0"


def location():
    return Path(
        os.getenv("WSMUSIC_BANK", Path(__file__).resolve().parents[2] / "runs/banks/vsco")
    ).resolve()


class Sampler:
    def __init__(self, preset, track):
        self.root = location()
        bank = self.root / "bank.json"
        if not bank.is_file():
            raise ValueError(
                "Install the CC0 bank with examples/atrium/fetch_bank.py or set WSMUSIC_BANK"
            )
        self.meta = read(bank)
        self.preset = preset
        self.choices = {}
        self.files = {}
        self.converted = {}
        self.count = {}
        for _, _, p, v in track["notes"]:
            if (p, v) in self.choices:
                continue
            name = preset["sample"]
            if name == "ensemble":
                name = "cello" if p < 57 else "viola" if p < 65 else "violin"
            rows = [s for s in self.meta["samples"] if s["voice"] == name]
            if not rows:
                raise ValueError("Unknown sample voice " + name)
            key = min(rows, key=lambda s: abs(p - s["root"]))["root"]
            velocity = 1 if v < 60 else 2 if v < 84 else 3
            if name in ("viola", "violin", "cello"):
                velocity = 1 if v < 69 else 3
            variants = [s for s in rows if s["root"] == key]
            layer = min(variants, key=lambda s: abs(s["layer"] - velocity))["layer"]
            variants = [s for s in variants if s["layer"] == layer]
            self.choices[p, v] = variants
            for item in variants:
                file = item["file"]
                if file in self.files:
                    continue
                path = (self.root / file).resolve(strict=True)
                if not path.is_relative_to(self.root):
                    raise ValueError("Invalid sample path")
                with path.open("rb") as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != item["sha256"]:
                        raise ValueError("Sample checksum failed: " + file)
                self.files[file] = item
        self.signature = [
            VERSION,
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            list(self.files.values()),
        ]

    def sample(self, p, v, seconds, frames, rate):
        variants = self.choices[p, v]
        item = variants[self.count.get(p, 0) % len(variants)]
        self.count[p] = self.count.get(p, 0) + 1
        file = item["file"]
        strings = item["voice"] in ("cello", "viola", "violin")
        if (file, p) not in self.converted:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=wavfile.WavFileWarning)
                sr, data = wavfile.read(self.root / file)
            y = data.astype(np.float64)
            if y.ndim == 1:
                y = np.repeat(y[:, None], 2, axis=1)
            y = sosfilt(butter(2, 40, "highpass", fs=sr, output="sos"), y, axis=0)
            # Trim irregular lead-in while retaining the hammer and bow attack.
            onset = np.argmax(np.max(abs(y), axis=1) > 0.036 * np.max(abs(y)))
            y = y[max(0, onset - int(sr * (0.055 if strings else 0.004))) :]
            ratio = Fraction(rate / sr * 2 ** ((item["root"] - p) / 12)).limit_denominator(800)
            y = resample_poly(y[: sr * 8], ratio.numerator, ratio.denominator, axis=0)
            rms = np.sqrt(np.mean(y[: int(rate * (1.4 if strings else 0.35))] ** 2))
            self.converted[file, p] = y * min(0.94 / max(1.0, abs(y).max()), 0.225 / max(1e-8, rms))
        sample = self.converted[file, p][:frames]
        t = np.arange(len(sample)) / rate
        release = self.preset.get("release", 0.65)
        attack = self.preset.get("attack", 0.15 if strings else 0.001)
        window = (1 - np.exp(-t / attack)) * np.exp(-4 * np.maximum(t - seconds, 0) / release)
        window *= np.minimum(1, (len(sample) - 1 - np.arange(len(sample))) / (0.05 * rate))
        out = np.zeros((frames, 2))
        out[: len(t)] = sample * (window * (v / 90) ** 1.3)[:, None]
        return out
