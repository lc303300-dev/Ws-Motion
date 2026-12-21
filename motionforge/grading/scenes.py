"""Explicit reference routing and joint fitting for shots from the same setup."""

from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from . import lighting
from .match import drift, fit, safe, transform


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1)
    assets: list[str] = Field(min_length=1)
    times: list[FiniteFloat] = Field(min_length=1)
    requireFaces: bool = False


class Routing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    scenes: list[Scene] = Field(min_length=1)

    def check(self, available, model):
        ids = set()
        used = set()
        for scene in self.scenes:
            if not scene.id.strip() or scene.id in ids:
                raise ValueError(f"Invalid or duplicate scene: {scene.id}")
            ids.add(scene.id)
            if scene.requireFaces and not model:
                raise ValueError(f"{scene.id}: --face-model is required")
            for asset in scene.assets:
                if asset in used or asset not in available:
                    raise ValueError(f"Duplicate or unknown scene asset: {asset}")
                used.add(asset)
        return used


def exposure_loss(row, target):
    weights = {
        "darkFraction": 1.0,
        "outsideP25": 0.012,
        "outsideP50": 0.008,
        "faceP90": 0.012,
        "separation": 0.008,
    }
    return sum(
        weight * abs(row[k] - target[k])
        for k, weight in weights.items()
        if k in row and k in target
    )


def joint_fit(batch, signature, target, require_faces):
    """Fit a single colour response per scene. Only use alternating training timestamps."""
    if any(len(frames) < 2 for frames in batch.values()):
        return {"strength": 0, "reason": "insufficient distinct frames", "params": {}}
    if require_faces:
        if "faceP50" not in target:
            raise ValueError("No faces detected in the selected reference")
        for frames in batch.values():
            if not all(any(s.boxes for s in part) for part in (frames[::2], frames[1::2])):
                return {"strength": 0, "reason": "face coverage missing", "params": {}}
    samples = [s for group in batch.values() for s in group[::2]]
    base = lighting.profile(samples)
    # A red wall or a black garment must not drive the entire shot's tone curve.
    # Limit colour changes from Colourway and estimate exposure from separate regions.
    params = fit(samples, signature)
    for key, bound in (("teal", 0.009), ("teal_mid", 0.006), ("orange", 0.008)):
        params[key] = float(np.clip(params[key], -bound, bound))
    params["sat"] = float(np.clip(params["sat"], 0.96, 1.09))
    params.update(c1=0.12, c2=0.35, c3=0.60, c4=0.85, knee=0.90, knee_gain=0.72)
    low = (target["outsideP25"] - base["outsideP25"]) / 255
    mid = (target["outsideP50"] - base["outsideP50"]) / 255
    face_delta = 0.0
    if "faceP90" in base and "faceP90" in target:
        face_delta = (target["faceP90"] - base["faceP90"]) / 255
    params.update(
        shadowLift=round(float(np.clip(0.55 * low + 0.18 * mid, -0.025, 0.066)), 5),
        highlightTrim=round(float(np.clip(0.55 * face_delta, -0.063, 0.015)), 5),
    )
    raw = {k: [lighting.measure(s.rgb, s.boxes) for s in frames] for k, frames in batch.items()}

    def trial(strength, offset):
        details = {}
        scores = []
        for key, frames in batch.items():
            old = raw[key][offset::2]
            new = []
            ok = True
            for s in frames[offset::2]:
                y = transform(s.rgb, params, strength)
                new.append(lighting.measure(y, s.boxes))
                ok &= safe(drift(s, y))
            report = lighting.review(old, new, target)
            gain = float(
                np.mean(
                    [
                        exposure_loss(x, target) - exposure_loss(y, target)
                        for x, y in zip(old, new, strict=True)
                    ]
                )
            )
            report.update(gain=round(gain, 5), safe=bool(ok and not report["violations"]))
            details[key] = report
            scores.append(gain)
        return {
            "strength": strength,
            "gain": round(float(np.mean(scores)), 5),
            "safe": all(r["safe"] and r["gain"] >= -0.002 for r in details.values()),
            "members": details,
        }

    trials = [trial(k, 0) for k in (0.0, 0.25, 0.5, 0.75, 1.0)]
    choice = max((t for t in trials if t["safe"]), key=lambda t: t["gain"])
    check = trial(choice["strength"], 1)
    reason = "matched"
    if choice["gain"] < 0.01:
        reason = "no reliable exposure gain"
    elif not check["safe"] or check["gain"] <= 0:
        reason = "scene validation veto"
    return {
        "strength": choice["strength"] if reason == "matched" else 0.0,
        "params": params,
        "reason": reason,
        "train": trials,
        "validation": check,
    }
