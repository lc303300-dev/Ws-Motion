"""Atrium, an original miniature for seven parts. Change the phrases here or edit the resulting JSON."""

from pathlib import Path
from wsmusic.score import read, save

ROOT = Path(__file__).parent
# Bass, tenor, inner voices, colour tone
harmony = {
    "Dmaj9": [38, 57, 61, 66, 76],
    "A/C#": [37, 52, 57, 64, 73],
    "Bm9": [35, 54, 57, 62, 73],
    "Gmaj9": [31, 50, 59, 66, 69],
    "Em9": [40, 55, 59, 62, 78],
    "Asus": [33, 52, 57, 62, 71],
    "F#m7": [30, 52, 57, 61, 69],
    "D/F#": [30, 50, 57, 62, 69],
    "G6": [31, 50, 55, 64, 71],
    "A7": [33, 52, 55, 61, 69],
    "D6": [38, 54, 57, 64, 71],
    "G/A": [33, 55, 59, 62, 69],
}
# lead entries = pitch, onset inside bar, length
ideas = {
    "A": (
        "Dmaj9 Bm9 Gmaj9 Asus D/F# G6 Em9 A7",
        [
            [(69, 0, 0.45), (76, 0.75, 1.4)],
            [(73, 0.5, 0.38), (71, 1, 1.6), (66, 3.5, 0.28)],
            [(69, 0, 0.4), (78, 0.75, 1.9), (76, 3, 0.42)],
            [(74, 0, 2.4)],
            [(69, 0, 0.42), (76, 0.75, 0.65), (78, 1.5, 1), (81, 3, 0.45)],
            [(79, 0, 1.35), (76, 2.5, 1)],
            [(71, 0, 0.45), (78, 0.75, 1.2), (76, 2.5, 0.48)],
            [(73, 0, 1.3), (69, 2, 1.3)],
        ],
    ),
    "B": (
        "Dmaj9 A/C# Bm9 F#m7 Gmaj9 D/F# Em9 G/A",
        [
            [(66, 0.04, 0.86), (69, 1, 1.32), (76, 2.5, 0.93), (74, 3.5, 0.48)],
            [(73, 0, 1.8), (69, 2, 1.1), (64, 3.5, 0.46)],
            [(66, 0, 0.94), (69, 1, 1.33), (73, 2.5, 0.45), (74, 3, 0.92)],
            [(76, 0, 1.6), (73, 2, 0.84), (69, 3, 0.46), (71, 3.5, 0.46)],
            [(78, 0, 1.41), (76, 1.5, 0.45), (74, 2, 0.82), (69, 3, 0.86)],
            [(66, 0, 1.2), (69, 1.5, 0.48), (74, 2, 1.4), (76, 3.5, 0.48)],
            [(79, 0, 1.42), (78, 1.5, 0.44), (76, 2, 0.93), (71, 3, 0.47), (74, 3.5, 0.46)],
            [(76, 0, 1.35), (74, 1.5, 0.48), (73, 2, 0.91), (69, 3, 0.46)],
        ],
    ),
    "C": (
        "Bm9 G6 Dmaj9 A/C# Gmaj9 F#m7 Em9 Asus",
        [
            [(74, 0.5, 0.26), (78, 1.25, 0.62), (73, 2.5, 0.37)],
            [(71, 0.75, 0.3), (69, 1.5, 1.1)],
            [(66, 0.5, 0.36), (69, 1.25, 0.65), (76, 2.5, 0.48), (78, 3.25, 0.35)],
            [(76, 0.5, 0.3), (73, 1.5, 0.48), (69, 2.25, 0.9)],
            [(71, 0.5, 0.42), (74, 1.25, 0.42), (81, 2.5, 0.84)],
            [(80, 0.75, 0.32), (76, 1.5, 0.64), (73, 3, 0.45)],
            [(71, 0.5, 0.38), (74, 1.25, 0.42), (79, 2.5, 0.33), (78, 3, 0.4)],
            [(76, 0.5, 0.36), (74, 1.5, 0.4), (69, 2.25, 1)],
        ],
    ),
}
finale = [
    [(81, 0, 1.4), (78, 1.5, 0.42), (76, 2, 0.92), (74, 3, 0.46), (69, 3.5, 0.48)],
    [(71, 0, 0.87), (74, 1, 0.83), (78, 2, 1.31), (76, 3.5, 0.43)],
    [(74, 0, 1.13), (71, 1.5, 0.45), (69, 2, 1.06)],
    [(74, 0.8, 1.23)],
]


def arrange(take, mode):
    chords, phrases = ideas[take]
    chords = chords.split()
    if mode == "full":
        chords += ["Dmaj9", "Bm9", "G6", "D6"]
        phrases = phrases + finale
    if mode == "short":
        chords = [chords[i] for i in (0, 1, 4)] + ["Dmaj9", "G6", "D6"]
        phrases = [phrases[i] for i in (0, 1, 4)] + [finale[0], finale[2], finale[3]]
    n = len(chords)
    reveal = 2 if n == 6 else 4
    sections = [[0, "Threshold"], [4 * reveal, "Open sky"]]
    if n != 8:
        sections += [[12 if n == 6 else 32, "Crown"], [4 * (n - 1) + 0.8, "Signature"]]
    parts = {p: dict(id=p, preset=p, notes=[], cc=[]) for p in read(ROOT / "template.json")}

    def note(p, t, d, pitch, v):
        parts[p]["notes"].append([round(t, 5), round(d, 5), pitch, v])

    for i, (ch, phrase) in enumerate(zip(chords, phrases)):
        t = i * 4
        end = i == n - 1 and n != 8
        peak = i == (3 if n == 6 else 8)
        base, a, b, c, e = harmony[ch]
        strength = (
            [61, 54, 60, 62, 76, 65, 70, 68, 85, 74, 58, 60][i]
            if n != 6
            else [62, 58, 73, 82, 58, 61][i]
        )
        for j, (p, off, len_) in enumerate(phrase):
            note("lead", t + off, len_, p, strength + [8, -5, 2, -9, -5][j])
        # Let the final chord speak three tenths of a second after bar 12.
        onset = t + (0.8 if end else 0)
        parts["keys"]["cc"].extend([[onset, 64, 100], [t + (2.55 if end else 3.83), 64, 0]])
        pattern = (
            [(0, a), (0.033, b), (0.07, c), (0.11, e)]
            if end
            else [(0, a), (0.026, b), (0.52, c), (1.5, e), (2.03, b), (2.76, c), (3.5, a + 12)]
        )
        if take == "A" and not end:
            pattern = [(0, b), (0.042, c), (1.96, a), (2.51, e)]
        if take == "C" and not end:
            pattern = [(0, a), (0.028, c), (1, b), (2, e), (2.035, c), (3.51, b)]
        thinning = (i == n - 2 and n != 8) or i == 7
        for j, (off, p) in enumerate(pattern):
            if (thinning and off > 2.5) or (i in (0, 1, 3) and j > 4):
                continue
            note(
                "keys",
                onset + off,
                1.35 if end else 0.42,
                p,
                strength + [10, 0, -6, -4, -10, -8, -13][j],
            )
        note("bass", onset, 1.0 if end else 2.65 if thinning else 3.55, base, strength + 2)
        if i >= reveal and not end and not thinning:
            note("bass", t + 3.55, 0.34, base + 12, strength - 17)
        if i or take == "B":
            for k, p in enumerate([a, b, c] + ([e] if i >= reveal else [])):
                note(
                    "strings",
                    onset + k * 0.018,
                    0.82 if end else 2.45 if thinning else 3.88,
                    p,
                    strength - 9 - k * 2,
                )
            parts["strings"]["cc"].extend(
                [[onset, 11, 72], [onset + 1.5, 11, 114 if peak else 103], [t + 3.92, 11, 66]]
            )
        if end:
            note("keys", onset, 0.98, 50, 74)
            note("pulse", onset, 0.8, 81, 56)
            continue
        if i >= 2 or take == "C":
            offsets = [0, 1, 1.75, 2.25, 3, 3.75] if take == "C" else [0.75, 1.5, 2.5, 3.25]
            for j, off in enumerate(offsets):
                if thinning and off >= 2 or (i < reveal and j % 2 and take != "C"):
                    continue
                note("pulse", t + off, 0.31, [c, b, a + 12, e, c, b][j], strength - 10 - 5 * (j % 2))
        if i >= reveal or take == "C" or (take == "A" and i > 1):
            for off in [0] if thinning else [0, 1.75, 2.5] if i % 2 else [0, 2.5]:
                note("drums", t + off, 0.29, 36, strength + 5 if not off else strength - 19)
            if not thinning:
                note("drums", t + 2.016, 0.21, 37, strength - 9)
                for j, off in enumerate([0.5, 1.5, 2.5, 3.25, 3.5]):
                    note("drums", t + off + 0.008, 0.14, 42, strength - 20 - (j % 2) * 12)
        if i in (reveal - 1, 7) or peak:
            note("air", t + 1.12, 2.86, e, 72 if not peak else 60)
    if n == 8:
        note("air", 26, 2.87, 69, 43)
    return dict(
        take=take,
        ppq=960,
        tempo=[[0, 96]],
        meter=[[0, 4, 4]],
        length_beats=n * 4,
        sections=sections,
        chords=[[i * 4, c] for i, c in enumerate(chords)],
        seed=741,
        tracks=list(parts.values()),
    )


if __name__ == "__main__":
    for take in ideas:
        for mode in ["sketch", "full", "short"]:
            save(ROOT / f"{take}-{mode}.json", arrange(take, mode))
