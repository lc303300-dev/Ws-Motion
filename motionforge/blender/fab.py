"""Read only downloaded Fab listings. No entitlement database or account access."""
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import quote_plus, unquote

from .bridge import digest
from motionforge.io import atomic_json

CACHE = Path(__file__).resolve().parents[2]/"tasks/_cache/fab"
CONFIG = Path(__file__).resolve().parents[2]/".motionforge/fab-libraries.json"
ALIASES = {"大理石":"marble", "白色":"white", "榆木":"elm", "木材":"wood", "木饰面":"veneer",
           "向日葵":"sunflower", "野草":"wild grass", "草":"grass", "植物":"plants",
           "砂岩":"sandstone", "岩石":"rock", "砖":"brick", "铺路石":"cobblestone",
           "金属":"metal", "混凝土":"concrete", "苔藓":"moss", "泥土":"soil", "木":"wood"}
MAPS = {"basecolor":"color", "albedo":"color", "roughness":"roughness", "normal":"normal",
        "opacity":"alpha", "metalness":"metallic", "metallic":"metallic", "displacement":"height",
        "ao":"ao", "cavity":"cavity", "translucency":"translucency", "bump":"bump",
        "gloss":"gloss", "specular":"specular"}


def library(path=None):
    root = path or os.getenv("MOTIONFORGE_FAB") or Path(os.getenv("ProgramData","C:/ProgramData"))/"Epic/EpicGamesLauncher/VaultCache/FabLibrary"
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("未找到 FabLibrary，请传 --library 或设置 MOTIONFORGE_FAB")
    return root


def inside(root, path):
    real = path.resolve(strict=True)
    if not real.is_relative_to(root) or not real.is_file():
        raise ValueError(f"文件不在指定资产目录内 {path.name}")
    return real


def package(root, meta):
    data = json.loads(inside(root,meta).read_bytes())
    if not data.get("isQuixel"):
        return None
    listing = data["listing"]
    uid = listing["uid"]
    folder = meta.parent
    fmt, quality = folder.parent.name, folder.name
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    desc = {}
    models, maps, conflicts = [], {}, set()
    for p in files:
        relative = p.relative_to(folder).as_posix()
        suffix = p.suffix.lower()
        if suffix == ".json" and p.stat().st_size < 32_000_000:
            info = json.loads(inside(root,p).read_bytes())
            if isinstance(info,dict) and info.get("id") and info.get("name"):
                desc = info
        if "billboard" in p.stem.lower():
            continue
        if suffix in {".fbx",".gltf",".glb"}:
            v = re.search(r"(?:^|_)Var([a-z0-9]+)(?:_|$)", p.stem, re.I)
            lod = re.search(r"(?:^|_)LOD(\d+)(?:_|$)",p.stem,re.I)
            models.append(dict(file=relative, variant=v[1].upper() if v else None,
                               lod=int(lod[1]) if lod else None))
        elif suffix in {".jpg",".jpeg",".png",".exr",".tif",".tiff"}:
            role = MAPS.get(p.stem.split("_")[-1].lower())
            if role:
                if role in maps:
                    conflicts.add(role)
                maps[role] = relative
    if fmt == "gltf":
        portable = [m for m in models if m["file"].lower().endswith("_nonue.gltf")]
        models = portable or models
    thumb = next((p for p in files if p.stem.lower()=="thumbnail"),None)
    area = next((v.get("value") for v in desc.get("meta",[]) if v.get("key")=="scanArea"),None)
    return dict(key=f"{uid}/{fmt}/{quality}", name=listing["title"], id=desc.get("id"), format=fmt,
                quality=quality, url="https://www.fab.com/listings/"+uid, scanArea=area,
                tags=[str(t) for t in (desc.get("tags") or [])+(desc.get("categories") or [])],
                thumbnail=str(inside(root,thumb)) if thumb else data.get("preview"), fileId=data.get("fileId"),
                folder=folder.relative_to(root).as_posix(),
                models=models, maps=maps, conflicts=sorted(conflicts), invertedNormal=data.get("invertedNormal"))


def roots(path=None):
    if path or os.getenv("MOTIONFORGE_FAB"):
        return [library(path)]
    values = json.loads(CONFIG.read_text(encoding="utf-8-sig")) if CONFIG.is_file() else []
    if not isinstance(values,list) or not all(isinstance(v,str) and Path(v).is_absolute() for v in values):
        raise ValueError("fab-libraries.json 需要绝对目录数组")
    locations = [CACHE/"downloads", *map(Path,values)]
    try:
        locations.append(library())
    except ValueError:
        pass
    return list(dict.fromkeys(p.resolve() for p in locations if p.is_dir()))


def index(root):
    locations = [root] if isinstance(root,Path) else root
    entries, warnings, seen = [], [], set()
    for location in locations:
        for meta in sorted(location.glob("*/*/*/metadata")):
            try:
                entry = package(location,meta)
                if entry and entry["key"] not in seen:
                    entry["library"] = str(location)
                    entries.append(entry)
                    seen.add(entry["key"])
            except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
                warnings.append(dict(path=str(meta),error=str(exc)))
    doc = dict(libraries=list(map(str,locations)),listings=len({e["url"] for e in entries}),
               packages=len(entries),warnings=warnings,entries=entries)
    atomic_json(CACHE/"index.json",doc)
    return doc


def keywords(query):
    words = (query or "").lower()
    for cn, en in ALIASES.items():
        words = words.replace(cn," "+en+" ")
    return words.split()


def search(doc, query, limit):
    terms = keywords(query)
    hits = []
    for item in doc["entries"]:
        title = item["name"].lower()
        text = " ".join([title,item["key"],str(item["id"]),*item["tags"]]).lower()
        if not all(t in text for t in terms):
            continue
        score = sum(t in title for t in terms)
        hits.append((score,dict(**{k:item[k] for k in ("key","name","id","thumbnail","url","scanArea","conflicts")},
                                maps=sorted(item["maps"]),models=len(item["models"]),
                                variants=sorted({m["variant"] for m in item["models"] if m["variant"]}),
                                lods=sorted({m["lod"] for m in item["models"] if m["lod"] is not None}))))
    hits.sort(key=lambda pair:-pair[0])
    return dict(localMatches=len(hits),results=[r for _,r in hits[:limit]],
                fabSearch="https://www.fab.com/search?q="+quote_plus("Quixel "+" ".join(terms)))


def stage(root, item, dest, variant=None, lod=None):
    if not dest or dest.exists() or dest.is_symlink() or dest.resolve().is_relative_to(root):
        raise ValueError("请指定素材库之外的新任务目录 -o")
    directory = (root/item["folder"]).resolve(strict=True)
    if not directory.is_relative_to(root):
        raise ValueError("来源目录越界")
    models = [m for m in item["models"] if (variant is None or m["variant"] == variant.upper())
              and (lod is None or m["lod"] == lod)]
    if item["format"] not in {"fbx","texture-set","gltf"} or item["conflicts"]:
        raise ValueError("不支持此格式或存在多套同名贴图，请检查索引")
    if item["format"] == "texture-set":
        if variant is not None or lod is not None:
            raise ValueError("纹理包没有模型变体或 LOD")
        selected = None
    else:
        if len(models) != 1:
            raise ValueError("需唯一匹配一个模型，请核对 --variant 和 --lod")
        selected = models[0]
    files = set(item["maps"].values())
    if item["format"] != "gltf" and "color" not in item["maps"]:
        raise ValueError("缺少底色贴图")
    if selected:
        model = Path(selected["file"])
        files.add(model.as_posix())
        if model.suffix.lower() == ".gltf":
            gltf = json.loads(inside(directory,directory/model).read_bytes())
            for link in gltf.get("buffers",[])+gltf.get("images",[]):
                uri = unquote(link.get("uri",""))
                if not uri or uri.startswith("data:"):
                    continue
                if ":" in uri or Path(uri).anchor:
                    raise ValueError("glTF 包含外部引用")
                ref = (directory/model.parent/uri).absolute()
                relative = Path(os.path.normpath(ref)).relative_to(directory)
                if relative.suffix.lower() not in {".bin",".png",".jpg",".jpeg",".webp",".ktx2"}:
                    raise ValueError("glTF 引用了非纹理或网格文件")
                files.add(relative.as_posix())
    dest.parent.mkdir(parents=True,exist_ok=True)
    manifest = {k:item[k] for k in ("name","id","key","url","scanArea","maps","invertedNormal")}
    manifest.update(model=selected,sha256={})
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        for file in sorted(files):
            src = inside(directory,directory/file)
            target = Path(temp)/file
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(src,target)
            value = digest(target)
            if not target.stat().st_size or value != digest(src):
                raise ValueError("复制校验失败 "+file)
            manifest["sha256"][file] = value
        atomic_json(Path(temp)/"asset.json",manifest)
        Path(temp).rename(dest)
    return dict(manifest=str((dest/"asset.json").resolve()),files=len(files),model=selected)


def command(args):
    if args.operation == "login":
        from .fab_session import run
        return run()
    root = roots(args.library)
    if args.operation in {"cloud","files","fetch"}:
        from .fab_cloud import command as cloud
        return cloud(args,root)
    cached = CACHE/"index.json"
    if args.operation == "index":
        doc = index(root)
        return {**{k:v for k,v in doc.items() if k!="entries"}, "index":str(cached)}
    if args.operation == "search":
        if not 1 <= args.limit <= 200:
            raise ValueError("结果数量须在 1–200")
        doc = json.loads(cached.read_text(encoding="utf-8")) if cached.is_file() else {}
        if doc.get("libraries") != list(map(str,root)):
            doc = index(root)
        return search(doc,args.query,args.limit)
    doc = json.loads(cached.read_text(encoding="utf-8")) if cached.is_file() else {}
    if doc.get("libraries") != list(map(str, root)):
        doc = index(root)
    matches = [e for e in doc["entries"] if e["key"] == args.query]
    if not matches:
        matches = [e for e in index(root)["entries"] if e["key"] == args.query]
    if len(matches) != 1:
        raise ValueError("请从 search 结果中选择唯一且已下载的完整 key")
    if args.output and any(args.output.resolve().is_relative_to(r) for r in root):
        raise ValueError("请指定素材库之外的新任务目录")
    return stage(Path(matches[0]["library"]),matches[0],args.output,args.variant,args.lod)
