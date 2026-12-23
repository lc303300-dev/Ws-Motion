"""Self-contained stereo preview instrument. No factory content required."""

import numpy as np
from scipy.signal import butter, sosfilt, oaconvolve
from .score import Clock

VERSION = "atrium-synth-1.0"
TAU = np.pi * 2


def noise(rng, t, rate, band):
    return sosfilt(butter(2, band, "bandpass", fs=rate, output="sos"), rng.standard_normal(len(t)))


def voice(kind, pitch, t, dur, v, rng, rate):
    f = 440 * 2 ** ((pitch - 69) / 12)
    x = TAU * f * t
    attack, release = 0.003, 0.16
    if kind == "felt":
        # Slightly stretched partials, beating unisons and a soft hammer transient
        y = np.zeros_like(t)
        for k, a in enumerate([1, 0.51, 0.24, 0.12, 0.082, 0.04, 0.028, 0.021], 1):
            phase = x * k * (1 + 0.00012 * k * k)
            y += (
                a
                * (0.7 * np.sin(phase) + 0.3 * np.sin(phase * 1.0014))
                * np.exp(-t * (0.82 + 0.18 * k + 0.04 * k * k) * (f / 310) ** 0.4)
                * v ** (0.17 * k)
            )
        y += 0.105 * noise(rng, t, rate, [340, 3200]) * np.exp(-58 * t)
        release = 0.32
    elif kind == "glass":
        y = (
            np.sin(x + 0.62 * v * np.exp(-5 * t) * np.sin(2 * x)) * 0.83
            + 0.22 * np.sin(2.001 * x) * np.exp(-2 * t)
            + 0.09 * np.sin(3.998 * x) * np.exp(-6 * t)
            + 0.062 * np.sin(5.43 * x) * np.exp(-11 * t)
        )
        y *= np.exp(-1.18 * t)
        attack, release = 0.005, 0.56
    elif kind == "bow":
        y = np.zeros_like(t)
        for k in [-1, 0, 1]:
            phase = x * (1 + k * 0.0036) + 0.19 * np.sin(
                TAU * rng.uniform(4.2, 5.6) * t + rng.uniform(0, TAU)
            )
            y += (
                np.arctan(1.8 * np.sin(phase))
                + 0.36 * np.sin(phase * 2)
                + 0.14 * np.sin(phase * 3)
                + 0.09 * np.sin(phase * 4)
            )
        y = y / 2.35 + 0.04 * noise(rng, t, rate, [1400, 5500])
        attack, release = 0.32, 0.48
    elif kind == "bloom":
        y = noise(rng, t, rate, [1400, 6200]) * 0.41 + 0.41 * np.sin(x) + 0.24 * np.sin(1.502 * x)
        y *= np.minimum(1, t / dur) ** 2.4
        release = 0.65
    elif kind == "wood":
        y = (np.sin(x) + 0.25 * np.sin(x * 3.93) * np.exp(-18 * t) + 0.14 * np.sin(2 * x)) * np.exp(
            -10 * t
        )
    elif kind == "round":
        y = np.tanh(1.2 * np.sin(x) + 0.28 * np.sin(2 * x) + 0.17 * np.sin(3 * x) * np.exp(-3 * t))
        attack, release = 0.045, 0.19
    elif kind == "kit":
        attack = 0.0009
        if pitch == 36:
            y = np.sin(TAU * (51 * t + 2.35 * (1 - np.exp(-35 * t)))) * np.exp(-11 * t)
        elif pitch == 37:
            y = (0.58 * np.sin(TAU * 680 * t) + noise(rng, t, rate, [850, 5700])) * np.exp(-32 * t)
        else:
            y = 0.54 * noise(rng, t, rate, [6400, 12900]) * np.exp(-35 * t)
    else:
        raise ValueError(f"Unknown instrument {kind}")
    return v**1.36 * y * (1 - np.exp(-t / attack)) * np.exp(-5 * np.maximum(t - dur, 0) / release)


def stem(brief, score, track, preset, sampler=None):
    clock = Clock(brief, score)
    rate, n = clock.rate, clock.length
    rng = np.random.default_rng(score["seed"] + sum(map(ord, track["id"])))
    kind = preset["voice"]
    out = np.zeros((n, 2))
    pedal = sorted((clock(t), v) for t, c, v in track["cc"] if c == 64)
    expr = sorted((clock(t), v) for t, c, v in track["cc"] if c == 11)
    for t, d, p, v in track["notes"]:
        start = clock(t)
        stop = clock(t + d)
        if any(i <= stop for i, _ in pedal):
            down = [a for i, a in pedal if i <= stop][-1] >= 64
            if down:
                stop = next((i for i, a in pedal if i > stop and a < 64), n)
        end = min(n, stop + int(rate * 0.9))
        grid = np.arange(end - start) / rate
        fraction = preset.get("blend", 1.0) if sampler else 0.0
        y = 0.0
        if fraction < 1:
            y = (1 - fraction) * voice(kind, p, grid, (stop - start) / rate, v / 100, rng, rate)[
                :, None
            ]
        if sampler:
            y = y + fraction * sampler.sample(p, v, (stop - start) / rate, end - start, rate)
        pan = preset["pan"]
        if kind in ("felt", "bow", "wood"):
            pan += np.clip((p - 60) * 0.018, -0.34, 0.34)
        out[start:end] += y * np.sqrt([1 - pan, 1 + pan])
    if expr:
        points, values = zip(*expr)
        out *= np.interp(np.arange(n), points, values)[:, None] / 110
    out *= preset["gain"]
    # Stereo early reflections plus a decorrelated diffuse return, folded into each stem
    for i in range(2):
        time = np.arange(int(rate * 2.4)) / rate
        ir = noise(rng, time, rate, [220, 6000]) * np.exp(-3.35 * time)
        ir[: int(0.032 * rate)] = 0
        ir *= 0.64 / np.linalg.norm(ir)
        for j, delay in enumerate([0.049, 0.079, 0.141, 0.226, 0.3125, 0.46875]):
            ir[round(rate * (delay + 0.009 * i))] += 0.42 / (1 + j * 0.39)
        out[:, i] += preset["send"] * oaconvolve(out[:, i], ir)[:n]
    tail = min(n, round(rate * 0.43))
    out[-tail:] *= np.linspace(1, 0, tail)[:, None] ** 1.7
    return out
