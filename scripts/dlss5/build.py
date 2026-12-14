"""Optional Windows helper. Run from an x64 VS developer prompt, with local headers."""
import argparse
import hashlib
from pathlib import Path
import os
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
CACHE = HERE.parents[1] / "tasks" / "_cache"
INSTALL = HERE.parents[1] / ".motionforge" / "dlss5"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headers", type=Path, default=CACHE / "ngx-probe")
    parser.add_argument("--dll", type=Path, default=CACHE / "magpie-research/nvngx_dlssnr.dll")
    args = parser.parse_args()
    with args.dll.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != "a8a237a967469c455a84654932b513ab656fbaa1e0c44504b1e1bf0890f902b8":
        parser.error("Expected the tested Magpie 310.9.16 compatibility DLL")
    out = CACHE / "dlss5"
    out.mkdir(exist_ok=True, parents=True)
    subprocess.run(["cl.exe", "/nologo", "/std:c++20", "/O2", "/DNDEBUG", "/DUNICODE", "/D_UNICODE",
                    "/I", str(HERE), "/I", str(args.headers.resolve()), "/utf-8", "/EHsc",
                    "/Fe:style0.exe", str(HERE / "worker.cpp"), "d3d12.lib", "dxgi.lib"],
                   cwd=out, env=dict(os.environ, TEMP=str(out), TMP=str(out)), check=True)
    INSTALL.mkdir(exist_ok=True, parents=True)
    for file in (args.dll, out / "style0.exe"):
        tmp = INSTALL / (file.name + ".tmp")
        shutil.copyfile(file, tmp)
        tmp.replace(INSTALL / ("nvngx_dlssnr.dll" if file == args.dll else file.name))


if __name__ == "__main__":
    main()
