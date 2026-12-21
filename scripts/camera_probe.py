"""Run with python -m scripts.camera_probe on a Windows AE workstation."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from motionforge.ae.spec2ae import Compiler
from motionforge.io import atomic_json, atomic_text
from motionforge.schema.project import Project

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT/"tasks/_cache/camera-sync"
CASES = ["640x360","360x640","960x280"]
RETIME = {
    "reverse":dict(playbackRate=-1),
    "loop":dict(mediaStart=.75,loop=True),
    "remap":dict(timeRemap={"k":[{"t":.25,"v":.5,"ease":"hold"},{"t":.75,"v":0},{"t":1.25,"v":.5}]}),
}
AE = Path("C:/Program Files/Adobe/Adobe After Effects 2025/Support Files/AfterFX.exe")


def setup(size, cache=CACHE):
    root = cache/size/"project"
    w,h = map(int,size.split("x"))
    movie = root/"assets/plate.mov"
    result = subprocess.run([sys.executable,"-B","-X","utf8","-m","motionforge","render-3d",
                             "scripts/three-sync-probe.mjs","--width",str(w),"--height",str(h),
                             "--fps","12","--duration","1","-o",str(movie),"--replace"],
                            check=True,stdout=subprocess.PIPE,encoding="utf-8",cwd=ROOT)
    snapshot = Path(json.loads(result.stdout)["cameraSync"])
    design = dict(width=w//2,height=h//2)
    layer = {"type":"video","id":"plate","assetId":"plate","fit":"stretch","in":.25,"out":1.25}
    asset = dict(type="video",src="assets/plate.mov",cameraSync="assets/"+snapshot.name,duration=1,fps=12)
    doc = dict(schemaVersion="1.0",meta=dict(designCanvas=design,renderCanvas=dict(width=w,height=h),
                                           duration=1.5,fps=12,title="Projection"),
               assets={"plate":asset},compositions={"main":dict(**design,duration=1.5,layers=[layer])})
    atomic_json(root/"spec.json",doc)


def retime(name, options, cache=CACHE):
    source = cache/CASES[0]/"project"
    root = cache/name/"project"
    doc = json.loads((source/"spec.json").read_text(encoding="utf-8"))
    doc["compositions"]["main"]["layers"][0].update(options,group="Shot/Plate")
    if name=="double-fps":
        doc["meta"]["fps"] = 24
    for key in ("src","cameraSync"):
        path = doc["assets"]["plate"][key]
        (root/path).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source/path,root/path)
    atomic_json(root/"spec.json",doc)


def run(direct=False):
    run_id = "render-"+str(time.time_ns())
    cases = CASES+list(RETIME)+(["double-fps"] if direct else [])
    cache = CACHE/"direct" if direct else CACHE
    for case in cases:
        root = cache/case/"project"
        project = Project.model_validate_json((root/"spec.json").read_text(encoding="utf-8"))
        if direct:
            from motionforge.ae.direct import export_direct
            export_direct(project,root,progress=lambda *_:None)
        else:
            Compiler(project,root,root.parent/"ae").compile()
        (cache/case/"ae"/run_id).mkdir(parents=True)
    result = cache/"measure.json"
    result.unlink(missing_ok=True)
    wrapper = cache/"run.jsx"
    atomic_text(wrapper, "var DIRECT="+json.dumps(direct)+", RUN="+json.dumps(run_id)+", PROBE="+json.dumps(cache.as_posix())+", CASES="+json.dumps(cases)
                +", BUILDER="+json.dumps((ROOT/"motionforge/ae/jsx/build.jsx").as_posix())+";\n"
                +Path(__file__).with_suffix(".jsx").read_text(encoding="utf-8"))
    subprocess.Popen([str(AE),"-m","-r",str(wrapper)],creationflags=subprocess.CREATE_NO_WINDOW,
                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for _ in range(150):
        if result.exists() and result.stat().st_size:
            atomic_text(cache/"render.txt",run_id)
            return
        time.sleep(1)
    raise TimeoutError(result)


if __name__ == "__main__":
    direct = "--direct" in sys.argv
    cache = CACHE/"direct" if direct else CACHE
    for case in CASES:
        setup(case,cache)
    for name,options in RETIME.items():
        retime(name,options,cache)
    if direct:
        retime("double-fps",{},cache)
    run(direct)
    from scripts.camera_report import report
    report(cache)
