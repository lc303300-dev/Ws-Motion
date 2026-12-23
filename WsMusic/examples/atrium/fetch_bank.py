"""Install selected CC0 multisamples with exact Git blob verification, outside the source tree."""

import concurrent.futures as cf
import hashlib
import json
import re
import time
import urllib.request
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REV = "440300901dfe9275fd84e0b7763af1f8443ae62e"
TARGET = ROOT / "runs/banks/vsco"
FOLDERS = {
    "piano": "Keys/Upright Nr1",
    "cello": "Strings/Cello Section/susvib",
    "violin": "Strings/Violin Section/susVib",
    "viola": "Strings/Viola Section/susvib",
    "harp": "Strings/Harp",
    "marimba": "Percussion/Marimba",
}


def fetch(path):
    for i in range(4):
        try:
            with urllib.request.urlopen(path, timeout=25) as r:
                return r.read()
        except OSError:
            if i == 3:
                raise
            time.sleep(1 + i)


def download(item):
    path = item["path"]
    name = Path(path).name
    voice = next((v for v, f in FOLDERS.items() if path.startswith(f + "/")), None)
    if not voice or not name.lower().endswith(".wav"):
        return
    pitch = re.search(r"_([A-G])(#?)([0-8])_", name)
    if not pitch:
        return
    note = (int(pitch[3]) + 2) * 12 + [0, 2, 4, 5, 7, 9, 11]["CDEFGAB".index(pitch[1])] + len(pitch[2])
    if voice in ("piano", "harp"):
        note -= 12
    lo, hi = {
        "piano": (43, 91),
        "violin": (60, 90),
        "viola": (49, 74),
        "cello": (40, 65),
        "harp": (45, 91),
        "marimba": (40, 97),
    }[voice]
    if note < lo or note > hi:
        return
    dest = TARGET / name
    data = (
        dest.read_bytes()
        if dest.exists()
        else fetch(
            "https://raw.githubusercontent.com/sgossner/VSCO-2-CE/"
            + REV
            + "/"
            + urllib.parse.quote(path)
        )
    )
    if (
        len(data) != item["size"]
        or hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest() != item["sha"]
    ):
        raise ValueError("Bad blob " + name)
    if not dest.exists():
        dest.write_bytes(data)
    layer = (
        1
        if any(i in name for i in ("_pp_", "_v1"))
        else 3
        if any(i in name for i in ("_f_", "_v2", "_v3"))
        else 2
    )
    return dict(file=name, voice=voice, root=note, layer=layer, sha256=hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    TARGET.mkdir(parents=True, exist_ok=True)
    tree = json.loads(
        fetch("https://api.github.com/repos/sgossner/VSCO-2-CE/git/trees/" + REV + "?recursive=1")
    )
    assert tree["sha"] == REV and not tree["truncated"]
    with cf.ThreadPoolExecutor(6) as pool:
        rows = list(filter(None, pool.map(download, tree["tree"])))
    print(len(rows), "samples checked")
    (TARGET / "bank.json").write_text(
        json.dumps(
            dict(
                revision=REV,
                license="CC0-1.0",
                source="https://github.com/sgossner/VSCO-2-CE",
                samples=rows,
            ),
            indent=2,
        ),
        encoding="utf-8",
    )
