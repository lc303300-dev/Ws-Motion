"""Build and run the offline Agent reader with standard Python. Does not deploy anything."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1]
if __package__ in ("",None):
    sys.path.insert(0,str(ROOT))

from motionforge.agent_output import compact
from motionforge.experience import BOOKS, catalog
from motionforge.experience_check import verify

MODULES=("__init__", "workspace", "io", "versions", "experience", "experience_check", "experience_tools", "experience_start",
         "experience_camera", "agent_output")
SKILL="""---
name: wsmotion-experience
description: Local creative decisions for scripts, boards, image and video prompts, camera, 3D, motion, editing, grading and sound. 策划、分镜、生成、运镜、三维、动效、剪辑、调色和声音。
---

For each new creative decision, reuse any relevant WsMotion experience already returned.
Otherwise run `python -I -S -B read.py --path auto --query "one CN/EN cue or ID"` once
from this skill directory with Python 3.11+. Keep project and private details out of the cue.
Skip routine operations and respect opt-outs. On a miss use `--path map` to select an ID.
Use, adapt or reject advice based on the brief and material. Verify the result.
Tool names refer to a separate workbench. This reader grants no permissions and runs no tools.
"""
READER='''"""Read a local experience record. Extract the whole zip, then run with Python 3.11+."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import sys

root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
from motionforge import workspace
from motionforge.agent_output import compact
from motionforge.experience import BOOKS, PACK

parser=argparse.ArgumentParser()
parser.add_argument("area",nargs="?",choices=("experience","guides"),default="experience")
parser.add_argument("--query",default="")
parser.add_argument("--path",default="")
parser.add_argument("--fields")
parser.add_argument("--since")
parser.add_argument("--limit",type=int,default=8)
parser.add_argument("--offset",type=int,default=0)
args=parser.parse_args()
if args.area=="guides":
    name=args.path.partition("/")[0]
    if name not in BOOKS and not PACK.fullmatch(name):
        parser.error("Use an av guide ID")
if args.fields:
    args.fields=[item.strip() for item in args.fields.split(",")]
try:
    result=workspace.inspect(**vars(args))
    if args.area=="experience" and args.path=="verify":
        manifest=json.loads((root/"manifest.json").read_text(encoding="utf8"))
        if result.get("version")!=manifest.get("version"):
            raise ValueError("Installed experience version differs from release")
        for name,expected in manifest["sha256"].items():
            path=root/name
            if not path.is_relative_to(root) or path.resolve()!=path:
                raise ValueError("Invalid release path")
            if name.endswith(".svg") and not path.exists():
                continue
            if sha256(path.read_bytes()).hexdigest()!=expected:
                raise ValueError("Changed release file "+name)
except (OSError,ValueError,TypeError,KeyError) as exc:
    sys.stdout.buffer.write((compact(dict(ok=False,error=str(exc)))+"\\n").encode("utf-8"))
    raise SystemExit(1)
sys.stdout.buffer.write((compact(result)+"\\n").encode("utf-8"))
'''


def files(root,art):
    report=verify(root)
    if not art:
        report["optionalArt"]=[]
    names=["motionforge/"+n+".py" for n in MODULES]
    names.extend("knowledge/guides/"+n+".guide.json" for n in BOOKS)
    names.extend(p.relative_to(root).as_posix() for p in (root/"knowledge/guides").glob("av-pack-*.guide.json"))
    names.append("knowledge/av/queries.json")
    names.extend("knowledge/av/"+n+".svg" for n in report["optionalArt"])
    contents={"read.py":READER.encode("utf-8"), "SKILL.md":SKILL.encode("utf-8")}
    for name in names:
        path=root/name
        if path.resolve()!=path or not path.is_file():
            raise ValueError("Missing or redirected release input "+name)
        # Keep byte-equivalent source checkouts on LF and CRLF machines reproducible.
        contents[name]=path.read_text(encoding="utf-8-sig").encode("utf-8")
    manifest=dict(**report, python=">=3.11", extract=True,
                  examplesCLI=["python -I -S -B read.py --path auto --query storyboard",
                               "python -I -S -B read.py --path map",
                               "python -I -S -B read.py --path av-sound/foley --fields try,check,tools",
                               "python -I -S -B read.py --path av-camera/R001 --fields moves",
                               "python -I -S -B read.py --path av-camera/R001/1 --fields phase,curve",
                               "python -I -S -B read.py guides --path av/quick",
                               "python -I -S -B read.py --path verify"],
                  sha256={k:sha256(v).hexdigest() for k,v in sorted(contents.items())})
    contents["manifest.json"]=compact(manifest).encode("utf-8")
    return contents,report


def smoke(directory, report):
    """A new interpreter with neither site-packages nor the checkout on sys.path."""
    def read(*args):
        proc=subprocess.run([sys.executable,"-I","-S","-B",str(directory/"read.py"),*args],
                            cwd=directory.parent,capture_output=True,encoding="utf-8",timeout=20)
        if proc.returncode:
            raise RuntimeError((proc.stdout+proc.stderr)[-800:])
        return json.loads(proc.stdout)
    if read("--path","verify")!=report:
        raise ValueError("Reader verification changed after packaging")
    selection=read("--path","map")
    recommendation=read("--path","auto","--query","跟拍")
    if (recommendation["id"]!="av-camera/follow" or not recommendation["optional"]
            or "cameraMotion" not in recommendation["data"]["tools"]["cut"]
            or not read("--path","auto","--query","只改字幕错别字").get("skipped")):
        raise ValueError("Isolated reader failed the creative decision check")
    if (selection["data"]!=read("guides","--path","av/index/map")["data"]
            or "riskFrames" not in read("--path","av-visual/crop","--fields","tools")["data"]["tools"]["cut"]):
        raise ValueError("Reader routes are not reachable")
    q=("--query","拟音脚步","--fields","check")
    sample=read(*q)
    if (sample["id"]!="av-sound/foley" or list(sample["data"])!=["check"]
            or read(*q,"--since",sample["cursor"])!={"unchanged":True}
            or not read("guides","--path","av-cases/R001")["data"]
            or read("experience","--query","复合运镜")["id"]!="av-camera/blend"
            or not read("experience","--path","av-camera/R001")["data"]["moves"]
            or len(read("guides","--path","av-camera/R081/1","--fields","curve")["data"]["curve"])!=9):
        raise ValueError("Isolated reader failed query, scope or unchanged check")


def build(*,art=True,root=ROOT):
    contents,report=files(root,art)
    folder=root/"outputs"/"experience-release"
    if folder.resolve()!=folder:
        raise ValueError("Release output must be a local directory")
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=folder) as scratch:
        scratch=Path(scratch)
        archive=scratch/"experience.zip"
        with ZipFile(archive,"x") as bundle:
            for name,data in sorted(contents.items()):
                entry=ZipInfo(name)
                entry.create_system=3
                entry.external_attr=0o100644 << 16
                bundle.writestr(entry,data,compress_type=ZIP_DEFLATED,compresslevel=9)
        test=scratch/"异机校验"
        with ZipFile(archive) as bundle:
            bundle.extractall(test)
        smoke(test,report)
        digest=sha256(archive.read_bytes()).hexdigest()
        dest=folder/("experience-"+digest[:16]+".zip")
        if dest.resolve()!=dest:
            raise ValueError("Release output must not be redirected")
        if dest.exists():
            if dest.read_bytes()!=archive.read_bytes():
                raise ValueError("Release filename conflict")
        else:
            archive.rename(dest)
    return dict(**report,archive=dest.relative_to(root).as_posix(),bytes=dest.stat().st_size,
                sha256=digest,smoke="isolated-stdlib",routes=len(catalog(root)))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text-only",action="store_true")
    print(compact(build(art=not parser.parse_args().text_only)))
