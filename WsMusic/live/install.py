"""Deploy a pinned AbletonOSC build with a loopback-only WsMusic control surface."""

import hashlib
import shutil
import subprocess
import tempfile
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REV = "0ca68214bd62c9b5cb641ca34006cfd70ba94430"
source = ROOT / ".cache" / "AbletonOSC"
library = Path.home() / "Documents/Ableton/User Library"
if not library.is_dir():
    raise SystemExit("Check Live User Library configuration first")
if not source.exists():
    subprocess.run(
        ["git", "clone", "https://github.com/ideoforms/AbletonOSC.git", str(source)], check=True
    )
    subprocess.run(["git", "checkout", "--detach", REV], cwd=source, check=True)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=source, encoding="utf-8").strip()


if git("rev-parse", "HEAD") != REV or git("status", "--porcelain"):
    raise SystemExit("Expected a clean, reviewed AbletonOSC tree at " + REV)
parent = library / "Remote Scripts"
parent.mkdir(exist_ok=True)
target = parent / "WsMusicOSC"
if target.exists():
    raise SystemExit("Already installed. Existing scripts are never overwritten.")
with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as tmp:
    stage = Path(tmp) / "WsMusicOSC"
    stage.mkdir()
    for name in ("manager.py", "LICENSE.md"):
        shutil.copyfile(source / name, stage / name)
    for name in ("abletonosc", "pythonosc"):
        for file in git("ls-files", name).splitlines():
            dest = stage / file
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source / file, dest)
    osc = stage / "abletonosc/osc_server.py"
    text = osc.read_text(encoding="utf-8")
    assert text.count("('0.0.0.0', OSC_LISTEN_PORT)") == 1
    osc.write_text(
        text.replace("('0.0.0.0', OSC_LISTEN_PORT)", "('127.0.0.1', OSC_LISTEN_PORT)"), encoding="utf-8"
    )
    shutil.copyfile(ROOT / "live/bridge.py", stage / "bridge.py")
    (stage / "location.py").write_text("RUNS=" + repr(str(ROOT / "runs")) + "\n", encoding="utf-8")
    shutil.copyfile(ROOT / "live/entrypoint.py", stage / "__init__.py")
    for p in stage.rglob("*.py"):
        compile(p.read_bytes(), str(p), "exec")
    receipt = dict(
        revision=REV,
        files={
            p.relative_to(stage).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in stage.rglob("*")
            if p.is_file()
        },
    )
    (stage / "wsmusic-install.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    shutil.copytree(stage, target)
print(target)