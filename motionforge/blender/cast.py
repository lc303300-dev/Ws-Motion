"""Optional actor toolkit. Downloads are explicit and never include third-party scripts."""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

from motionforge.io import atomic_json

MH = "https://raw.githubusercontent.com/makehumancommunity/makehuman/a8bc2d54ff0ac92e78ff71431b1023eda42bf482/makehuman/data/"
NV = "NVlabs/motionbricks/54fc563aeaaf819a753d72cc9fdc6713989cdd43/motionbricks/assets/"
LFS = "https://media.githubusercontent.com/media/" + NV
FILES = {
    "asian-female-young.target": (MH+"targets/macrodetails/asian-female-young.target",
                                 "095fe79694fa19e1fe98d93009ec116199bd524e081c640351a10eccf2cca1eb"),
    "asian-male-young.target": (MH+"targets/macrodetails/asian-male-young.target",
                               "ed2e8c191cb6b87b4a2d97c80486acb2604fa549316c7aa2a738a5d5a14334dc"),
    "base.obj": (MH+"3dobjs/base.obj","8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c"),
    "default_weights.mhw": (MH+"rigs/default_weights.mhw","0f3641d651ae3d00ad6b4ccee43142edb109d3bd909d27d9e4139ef1beed8625"),
    "default.mhskel": (MH+"rigs/default.mhskel","99f179bce0aa850b45d4191a1d0d234c5851f881c057439470ded3bddf729a24"),
    "system.zip": ("https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip",
                   "b542127a8e25547c7c29c19f2d1d2adb9a664c80396ecd694095dbc8028a0107"),
    "rest.usd": (LFS+"human/soma_base_skel_minimal_no_root.usd","4ab93d78a0f1c06d3bcbedee5ceebb5d9d5b002fd0a88638e9399ed80b61871d"),
    "soma_n1.json": ("https://raw.githubusercontent.com/"+NV+"onnx/soma/soma_n1.json","ed41ab5bf481383fa46bdf0322b0c1b96426973e5038b731bc31276121051aaa"),
    "mmm_v6_soma_fp32.onnx": (LFS+"onnx/soma/mmm_v6_soma_fp32.onnx","856419dc72aeb14e591eebf4dd0ea05734a2506ddb00bcd39dd6dac2ad60f4fb"),
}


def check(path, expected):
    if not path.is_file():
        return "missing"
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream,"sha256").hexdigest()
    return "ok" if digest == expected else "mismatch"


def prepare(root, fetch=False):
    status = {}
    for name, (url, expected) in FILES.items():
        target = root/name
        state = check(target,expected)
        if fetch and state == "missing":
            root.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                part = Path(tmp)/name
                with urlopen(url,timeout=180) as response, part.open("xb") as stream:
                    shutil.copyfileobj(response,stream)
                if check(part, expected) != "ok":
                    raise ValueError("上游文件摘要不匹配，请核对来源 "+name)
                if target.exists() or target.is_symlink():
                    raise FileExistsError(target)
                part.rename(target)
            state = "ok"
        status[name] = state
    missing = [k for k in ("onnxruntime","pxr") if importlib.util.find_spec(k) is None]
    return dict(files=status, missingPython=missing, ready=not missing and set(status.values())=={"ok"})


def validate_actors(plan):
    actors = plan.get("actors",[{}])
    if not isinstance(actors,list) or not actors:
        raise ValueError("actors 至少需要一个角色")
    for a in actors:
        if not isinstance(a,dict) or a.get("look","female") not in ("female","male"):
            raise ValueError("角色预设应为 female 或 male")
        if a.get("lod",0) not in (0,1,2,3) or type(a.get("start",1)) is not int or a.get("start",1)<1:
            raise ValueError("lod 取 0–3，start 从 1 开始")
        pos = a.get("position",[0,0,0])
        if len(pos)!=3 or not all(math.isfinite(v) for v in [*pos,a.get("yaw",0)]):
            raise ValueError("position 需要三个有限坐标")
    return actors


def command(args):
    from .bridge import launch
    library = args.library.resolve()
    op = args.operation
    if op in ("setup","status"):
        result = prepare(library,op=="setup")
        if op=="setup" and not result["ready"]:
            raise ValueError("请核对依赖和文件摘要 "+str(result))
        return result
    source = args.source.resolve(strict=True) if args.source else None
    if not args.work:
        raise ValueError("指定 --work 新目录")
    work = args.work.resolve()
    if op=="audit":
        if not source or source.suffix.lower()!=".blend":
            raise ValueError("audit 需要 --source 指向 .blend")
        plan = {}
    else:
        plan = json.loads(source.read_text(encoding="utf-8-sig")) if source else {}
        if not isinstance(plan,dict):
            raise ValueError("方案应为 JSON 对象")
        if op=="build":
            validate_actors(plan)
        result = prepare(library)
        if not result["ready"]:
            raise ValueError("请先安装 cast 依赖并运行 cast setup "+str(result))
    work.mkdir(parents=True,exist_ok=False)
    if op!="audit":
        from .soma import generate
        import numpy as np
        motion = generate(library,plan)
        atomic_json(work/"motion.json",motion)
        atomic_json(work/"sources.json",{k:dict(url=url,sha256=h) for k,(url,h) in FILES.items()})
        points = np.asarray(motion["xyz"])
        airborne = int((np.max(motion["contacts"],axis=1)<.25).sum())
        summary = dict(frames=len(points),fps=30,displacement=(points[-1,0]-points[0,0]).round(4).tolist(),
                       airborneFrames=airborne, motion=str(work/"motion.json"))
        if op=="motion":
            return summary
        plan["motionReport"] = summary
        for item in plan.get("assets",[]):
            item["file"] = str(((source.parent if source else Path.cwd())/item["file"]).resolve(strict=True))
    atomic_json(work/"plan.json",plan)
    expected = [work/"cast-report.json"]
    native = ["-b","--factory-startup","--disable-autoexec"]
    if op=="audit":
        native.append(str(source))
    else:
        expected.append(work/"actors.blend")
    native += ["-P",str(Path(__file__).with_name("cast_native.py").resolve()),"--",op,str(library),str(work)]
    launch(work,native,expected)
    return dict(outputs=list(map(str,expected)),**json.loads(expected[0].read_text(encoding="utf-8"))["summary"])

