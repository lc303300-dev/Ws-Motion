"""Second mix. Retain the original pitches, thin percussion, let the closing chord ring."""

from pathlib import Path
from wsmusic.score import read, save

root = Path(__file__).parent
palette = read(root / "chamber.json")
palette["strings"].update(gain=0.087, send=0.34, attack=0.22)
palette["keys"].update(gain=0.152, pan=-0.12, send=0.34)
palette["lead"].update(gain=0.167, pan=0.09, send=0.33)
palette["drums"].update(gain=0.09)
save(root / "room.json", palette)
for variant in ["full", "short"]:
    score = read(root / f"release-{variant}.json")
    for t in score["tracks"]:
        for event in t["notes"]:
            start, d, p, v = event
            if t["id"] == "drums" and p == 37:
                event[3] = v - 10
            if start >= score["length_beats"] - 3.21 and t["id"] in ("strings", "lead", "keys"):
                event[1] += 0.38
                event[3] = v - 5
        if t["id"] == "keys":
            t["cc"][-1][0] = score["length_beats"] - 0.86
    save(root / f"room-{variant}.json", score)
