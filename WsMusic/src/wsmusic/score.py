"""Beats are absolute quarter notes. Time conversion rounds only at the output boundary."""

from fractions import Fraction as F
from pathlib import Path
import json
import re
import mido


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, data):
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def picture(data, bpm, rate=48000):
    fps = F(*data["fps"])
    return dict(
        version=1,
        id=data["id"],
        sample_rate=rate,
        fps=data["fps"],
        duration_samples=round(rate * data["frames"] / fps),
        tempo_bpm=bpm,
        meter=[4, 4],
        anchors=[dict(frame=i, role=role) for i, role in data["markers"]],
        style=data["style"],
    )


def check_map(events):
    positions = [e[0] for e in events]
    if not positions or positions[0] != 0 or positions != sorted(set(positions)):
        raise ValueError("Tempo and meter maps must start at zero and increase")


class Clock:
    def __init__(self, brief, score):
        self.rate = brief["sample_rate"]
        self.length = brief["duration_samples"]
        self.tempo = score["tempo"]
        check_map(self.tempo)
        check_map(score["meter"])
        if min(self.rate, self.length, *[b for _, b in self.tempo]) <= 0:
            raise ValueError("Invalid tempo or duration")

    def __call__(self, beat):
        point = F(str(beat))
        if point < 0:
            raise ValueError("Negative time")
        seconds = F()
        for i, (start, bpm) in enumerate(self.tempo):
            stop = min(point, F(str(self.tempo[i + 1][0]))) if i + 1 < len(self.tempo) else point
            seconds += (stop - F(str(start))) * 60 / F(str(bpm))
            if stop == point:
                break
        return round(seconds * self.rate)


def cues(brief, score):
    clock = Clock(brief, score)
    result = []

    def add(role, sample, source, **fields):
        if not 0 <= sample < clock.length:
            raise ValueError("Cue outside timeline")
        result.append(
            dict(id=f"cue-{len(result):03}", role=role, sample=sample, source=source, **fields)
        )

    for a in brief["anchors"]:
        add(a["role"], round(a["frame"] * clock.rate / F(*brief["fps"])), "picture", frame=a["frame"])
    for beat, name in score["sections"]:
        add("section", clock(beat), "score", name=name)
    for i, (beat, n, d) in enumerate(score["meter"]):
        if min(n, d) <= 0 or d & (d - 1):
            raise ValueError("Invalid meter")
        end = score["meter"][i + 1][0] if i + 1 < len(score["meter"]) else float("inf")
        k = 0
        while beat < end and clock(beat) < clock.length:
            add("beat" if k % n else "downbeat", clock(beat), "score", beat=float(beat))
            beat = F(str(beat)) + F(4, d)
            k += 1
    return sorted(result, key=lambda x: x["sample"])


def validate(brief, score, template):
    clock = Clock(brief, score)
    if brief["sample_rate"] != 48000:
        raise ValueError("This instrument bank is calibrated for 48 kHz")
    ids = {"ensemble"}
    for track in score["tracks"]:
        name = track["id"]
        if (
            not re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]*", name)
            or name.casefold() in ids
            or Path(name).is_reserved()
        ):
            raise ValueError("Invalid or duplicate track ID")
        ids.add(name.casefold())
        if track["preset"] not in template:
            raise ValueError(f"Missing preset for {name}")
        for t, d, p, v in track["notes"]:
            if not (0 <= clock(t) < clock.length and d > 0 and 0 <= p <= 127 and 1 <= v <= 127):
                raise ValueError(f"Invalid note on {name}")
        for t, c, v in track["cc"]:
            if clock(t) > clock.length or not (0 <= c <= 127 and 0 <= v <= 127):
                raise ValueError("Invalid controller")
    drums = sum(template[t["preset"]]["voice"] == "kit" for t in score["tracks"])
    if len(ids) == 1 or len(ids) - 1 - drums > 15 or drums > 1:
        raise ValueError("Expected up to 15 melodic tracks and one drum kit")


def midi(folder, score, template, length_beats):
    folder.mkdir(exist_ok=True)
    ppq = score["ppq"]

    def track(name, events):
        dest = mido.MidiTrack()
        dest.name = name
        previous = 0
        for t, priority, msg in sorted(events, key=lambda e: e[:2]):
            tick = round(t * ppq)
            dest.append(msg.copy(time=tick - previous))
            previous = tick
        dest.append(mido.MetaMessage("end_of_track", time=max(0, round(length_beats * ppq) - previous)))
        return dest

    meta = track(
        "Tempo",
        [(t, 0, mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(b))) for t, b in score["tempo"]]
        + [
            (t, 1, mido.MetaMessage("time_signature", numerator=n, denominator=d))
            for t, n, d in score["meter"]
        ]
        + [(t, 2, mido.MetaMessage("marker", text=s)) for t, s in score["sections"]],
    )

    def export(name, parts):
        m = mido.MidiFile(type=1, ticks_per_beat=ppq, charset="utf-8")
        m.tracks.extend([meta, *parts])
        m.save(folder / (name + ".mid"))

    parts = []
    channels = iter([*range(9), *range(10, 16)])
    for part in score["tracks"]:
        preset = template[part["preset"]]
        ch = 9 if preset["voice"] == "kit" else next(channels)

        def msg(kind, **kwargs):
            return mido.Message(kind, channel=ch, **kwargs)

        events = [(0, 0, msg("program_change", program=preset["program"]))]
        for t, c, v in part["cc"]:
            events.append((t, 1, msg("control_change", control=c, value=v)))
        for t, d, p, v in part["notes"]:
            events.extend(
                [
                    (t, 3, msg("note_on", note=p, velocity=v)),
                    (t + d, 2, msg("note_off", note=p, velocity=0)),
                ]
            )
        parts.append(track(part["id"], events))
        export(part["id"], parts[-1:])
    export("ensemble", parts)
