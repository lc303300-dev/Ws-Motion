from pathlib import Path
from wsmusic.score import read, save

root = Path(__file__).parent
s = read(root / "release-full.json")
tr = s["tracks"][0]
for key in ("cc", "notes"):
    tr[key] = [x for x in tr[key] if x[0] < 16]
s.update(tracks=[tr], length_beats=16, sections=s["sections"][:1], chords=s["chords"][:4])
b = read(root / "brief.json")
b.update(id="atrium-pilot", duration_samples=480000, anchors=b["anchors"][:1])
save(root / "pilot.json", s)
save(root / "pilot-brief.json", b)
