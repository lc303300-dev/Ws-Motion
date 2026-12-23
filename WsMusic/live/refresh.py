"""Refresh only managed files whose hashes still match our installation receipt."""

from pathlib import Path
from hashlib import sha256
import json
import tempfile

folder = Path.home() / "Documents/Ableton/User Library/Remote Scripts/WsMusicOSC"
receipt = folder / "wsmusic-install.json"
data = json.loads(receipt.read_text(encoding="utf-8"))
original = {}
changes = {}
for dest, src in [("__init__.py", "entrypoint.py"), ("bridge.py", "bridge.py")]:
    file = folder / dest
    old = file.read_bytes()
    if data["files"][dest] != sha256(old).hexdigest():
        raise SystemExit("Refusing to overwrite local edits in " + dest)
    content = Path(__file__).with_name(src).read_bytes()
    compile(content, dest, "exec")
    if content != old:
        original[file] = old
        changes[file] = content
        data["files"][dest] = sha256(content).hexdigest()

if changes:
    changes[receipt] = json.dumps(data, indent=2).encode("utf-8")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        for file, content in changes.items():
            (Path(temp) / file.name).write_bytes(content)
        updated = []
        try:
            for file in changes:
                (Path(temp) / file.name).replace(file)
                updated.append(file)
        except OSError:
            for file in reversed(updated):
                file.write_bytes(original[file])
            raise
    print("Installed. The next control surface load will use the Live 12 entry point.")
else:
    print("Already up to date.")
