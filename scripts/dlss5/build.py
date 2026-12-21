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
    parser.add_argument("--passes-only", action="store_true", help="Leave installed legacy worker and DLL untouched")
    parser.add_argument("--preview-only", action="store_true", help="Build the optional Studio preview adapter only")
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
    targets = {"style0-passes.exe": out / "style0.exe"}
    if not args.passes_only:
        targets.update({"nvngx_dlssnr.dll": args.dll, "style0.exe": out / "style0.exe"})
        targets["preview.exe"] = out / "style0.exe"
    if args.preview_only:
        targets = {"preview.exe": out / "style0.exe"}
    for name, file in targets.items():
        tmp = INSTALL / (name + ".tmp")
        shutil.copyfile(file, tmp)
        tmp.replace(INSTALL / name)


if __name__ == "__main__":
    main()
