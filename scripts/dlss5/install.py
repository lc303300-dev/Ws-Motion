"""Install project-local community runtimes from pinned archives, then test on GPU."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CACHE = ROOT / "tasks/_cache"
SETUP = CACHE / "setup"
VE = CACHE / "visual-enhancer/v28"
MAGPIE = ("https://github.com/SAOG0721/Magpie/releases/download/"
          "v0.6.14-experimental/DLSSNR-DLL-Options.zip",
          "1f900df1063e3ffca632220e7f1830ab0b22ea56aac629ad9e858c3a13115ec1")
ENHANCER = ("https://github.com/Merserk/dlss5-visual-enhancer/releases/download/"
            "v28.0/Visual.Enhancer.v28.0.zip",
            "57ebbd4126770c54d602b752fd4eb81517b15373c78bae30e9e02a5940a4c922")
CLI_HASH = "5ff9788c7a2e85bd65dd5bcd30c6604f3192850e3dabeff40486ebcea9036e5d"
MEMBER = "Community-Patched-310.9.16-RTX20-RTX30-RTX40-Series/nvngx_dlssnr.dll"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(path, url, expected):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        part = path.with_suffix(path.suffix + ".part")
        subprocess.run(["curl.exe", "-fsSL", "--proto", "=https", "--retry", "3",
                        "--connect-timeout", "30", "-C", "-", "-o", str(part), url], check=True)
        if digest(part) != expected:
            raise ValueError(f"SHA-256 mismatch. Inspect and move aside {part}")
        part.replace(path)
    elif digest(path) != expected:
        raise ValueError(f"Unexpected file, refusing to overwrite {path}")
    return path


def header(item):
    name, entry = item
    return fetch(CACHE / "ngx-probe" / name, entry["url"], entry["sha256"])


def install():
    if sys.platform != "win32" or sys.version_info[:2] != (3, 11):
        raise RuntimeError("Use Windows x64 Python 3.11")
    for tool in ("cl.exe", "curl.exe", "ffmpeg.exe", "ffprobe.exe"):
        if not shutil.which(tool):
            raise RuntimeError(f"Missing {tool}. Use an x64 VS developer shell with FFmpeg.")
    if os.getenv("MOTIONFORGE_VE_CLI") and Path(os.environ["MOTIONFORGE_VE_CLI"]).resolve() != VE / "VE_CLI.exe":
        raise RuntimeError("MOTIONFORGE_VE_CLI overrides the pinned package. Clear it in this shell.")
    headers = json.loads((HERE / "headers.json").read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(header, headers.items()))
    archive = fetch(SETUP / "mag.zip", *MAGPIE)
    ve_zip = fetch(SETUP / "ve.zip", *ENHANCER)
    if not VE.exists():
        VE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=VE.parent) as temp:
            stage = Path(temp) / "v28"
            with ZipFile(ve_zip) as package:
                package.extractall(stage)
            if digest(stage / "VE_CLI.exe") != CLI_HASH:
                raise ValueError("Unexpected VE_CLI.exe")
            stage.rename(VE)
    if digest(VE / "VE_CLI.exe") != CLI_HASH:
        raise ValueError(f"Move existing {VE} aside before reinstalling")
    with tempfile.TemporaryDirectory(dir=SETUP) as temp:
        dll = Path(temp) / "nvngx_dlssnr.dll"
        with ZipFile(archive) as package, package.open(MEMBER) as src, dll.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        subprocess.run([sys.executable, "-X", "utf8", str(HERE / "build.py"), "--dll", str(dll),
                        "--headers", str(CACHE / "ngx-probe")],
                       cwd=ROOT, check=True)
    subprocess.run([sys.executable, "-X", "utf8", str(HERE / "verify.py")], cwd=ROOT, check=True,
                   env=dict(os.environ, MOTIONFORGE_VE_CLI=str(VE / "VE_CLI.exe")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--community", required=True, action="store_true",
                        help="Use the community-modified Magpie DLL and Visual Enhancer 28")
    parser.parse_args()
    install()
