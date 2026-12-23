from pathlib import Path
from wsmusic.score import picture, read, save

root = Path(__file__).parent
for mode, offset in [("full", 32), ("short", 12)]:
    score = read(root / f"B-{mode}.json")
    lead = score["tracks"][1]
    lead["notes"] = [note for note in lead["notes"] if note[0] < offset or note[0] >= offset + 4]
    lead["notes"].extend(
        [
            [offset + t, d, p, v]
            for t, d, p, v in [
                (0, 1.15, 81, 97),
                (1.25, 0.19, 78, 66),
                (1.5, 0.39, 81, 75),
                (2, 1.17, 88, 66),
                (3.25, 0.32, 86, 71),
                (3.63, 0.26, 81, 59),
            ]
        ]
    )
    lead["notes"].append([score["length_beats"] - 3.2, 0.78, 86, 46])
    lead["notes"].sort()
    if mode == "short":
        for note in lead["notes"]:
            if note[0] == 12:
                note[0] = 12.032
    save(root / f"release-{mode}.json", score)

short = read(root / "picture.json")
short.update(frames=375, markers=[[0, "open"], [125, "reveal"], [188, "climax"], [325, "logo"]])
save(root / "short.json", picture(short, 96))
palette = read(root / "template.json")
palette["air"]["gain"] = 0.04
palette["drums"]["gain"] = 0.122
palette["strings"]["gain"] = 0.067
palette["keys"]["gain"] = 0.115
save(root / "release.json", palette)
