"""Local production inbox. Read only explicit project families and known generation receipts."""
import hashlib
import json
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from motionforge.io import file_digest, publish_new
from motionforge.schema.project import resolve_asset
from motionforge.versions import split_key
from .cut_edits import compile_edits
from .media_cache import file_stamp
from .media_import import import_name, probe_import


def identifier(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


@lru_cache(maxsize=1024)
def _digest(path, stamp):
    value = file_digest(path)
    if file_stamp(path) != stamp:
        raise ValueError("读取时原始文件发生变化")
    return value


def fingerprint(path):
    """Share full-file reads between provenance, dry runs and registration."""
    return _digest(path, file_stamp(path))


@lru_cache(maxsize=1024)
def receipt(path, stamp, size, inode=None):
    if size>256000:
        return None
    try:
        raw = path.read_text(encoding="utf-8-sig")
        record=json.loads(raw)
        if not isinstance(record,dict):
            return None
        task=record.get("submit") or record.get("submitId")
        prompt=record.get("prompt")
        if (not isinstance(task,str) or not 0<len(task)<=240 or not isinstance(prompt,str)
                or not prompt or not (record.get("node") or record.get("videoNodeId"))):
            return None
        result=dict(taskId=task,prompt=prompt[:50000],label=str(record.get("name") or path.stem)[:200])
        src = record.get("src", [])
        order = src if isinstance(src, list) else [src]
        nodes = [n for n in order if isinstance(n, str) and re.fullmatch(r"node_[a-zA-Z0-9_-]{1,160}", n)]
        nodes.extend(re.findall(r"\{\{node:(node_[a-zA-Z0-9_-]{1,160})\}\}", prompt))
        if nodes:
            result["nodes"] = list(dict.fromkeys(nodes))[:64]
        if record.get("videoNodeId") and record.get("resourceId") and isinstance(record.get("storySource"),str):
            result["storySource"]=record["storySource"]
            for k in ("model","resolution","ratio"):
                if isinstance(record.get(k),str):
                    result[k]=record[k][:120]
        return result, identifier(raw)
    except (ValueError,OSError):
        return None


def _canvas_batches(work):
    """A checked canvas.json pairs an original prompt with exactly one source, never a graded cut."""
    for folder in sorted(work.glob("AI*")):
        try:
            file = folder/"canvas.json"
            if not file.is_file() or file.resolve() != file or file.stat().st_size > 256000:
                continue
            config = json.loads(file.read_text(encoding="utf-8-sig"))
            if not isinstance(config, dict) or config.get("accepted") is not True or not config.get("projectId"):
                continue
            dest = work.parent/"04-deliver"/folder.name
            if not dest.is_dir() or dest.resolve() != dest:
                continue
            for suffix in ("Id", "A", "B"):
                submit = config.get("submit" + suffix)
                if not isinstance(submit, str) or not 0 < len(submit) <= 240:
                    continue
                if suffix == "Id":
                    prompt = dest/"即梦提示词.md"
                    sources = list(dest.glob("*-sample.mp4"))
                else:
                    prompt = folder/(suffix + ".md")
                    if not config.get("node" + suffix):
                        continue
                    sources = [p for directory in (dest, dest/"Dreamina")
                               for p in directory.glob(suffix+"-*.mp4") if not p.stem.endswith("-stage")]
                if len(sources) != 1 or not prompt.is_file() or prompt.resolve() != prompt or prompt.stat().st_size > 200000:
                    continue
                raw = prompt.read_bytes()
                inputs = config.get("inputs", {})
                if not isinstance(inputs, dict) or inputs.get(prompt.name) != hashlib.sha256(raw).hexdigest():
                    continue
                text = raw.decode("utf-8-sig").strip()
                if text:
                    yield sources[0], file.stat().st_mtime_ns, folder.name, dict(
                        taskId=submit, prompt=text[:50000], label=sources[0].stem[:200]), identifier(text)
        except (OSError, ValueError, RuntimeError):
            continue


def _records(work):
    if not work.is_dir() or work.resolve() != work:
        return
    for folder in (work, work/"film", work/"video-backgrounds"):
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        # Work folders often contain hundreds of plans and review reports. Pair
        # same-stem files from a single directory listing before touching the disk.
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        available = {os.path.normcase(name) for name in names}
        for name in sorted(names, key=os.path.normcase):
            if name.startswith("spec") or not os.path.normcase(name).endswith(".json"):
                continue
            if folder.name != "video-backgrounds" and os.path.normcase(name[:-5] + ".mp4") not in available:
                continue
            file = folder / name
            try:
                if not file.is_file() or file.resolve() != file:
                    continue
                info = file.stat()
                parsed = receipt(file, info.st_mtime_ns, info.st_size, info.st_ino)
                if parsed:
                    meta, revision = parsed
                    path = file.with_suffix(".mp4")
                    if "storySource" in meta:
                        meta = dict(meta)
                        rel = Path(meta.pop("storySource"))
                        if (folder.name!="video-backgrounds" or not rel.parts or rel.parts[0] not in ("project","02-work")
                                or ".." in rel.parts or rel.suffix.lower()!=".mp4" or ":" in str(rel)):
                            continue
                        path = work.parent/rel
                    yield path, info.st_mtime_ns, folder.name, meta, revision
            except (OSError, RuntimeError):
                continue
    yield from _canvas_batches(work)


def historical(catalog, key, *, files=None):
    base = split_key(key)[0]
    seen = set()
    if base not in catalog.roots or base == ".":
        return
    for member in catalog.groups[catalog.roots[base]]:
        if member in catalog.trashed:
            continue
        task = catalog.paths[member].parent.parent
        for path, stamp, batch, meta, receipt_id in _records(task/"02-work"):
            try:
                if meta["taskId"] in seen or not path.is_file() or path.resolve() != path:
                    continue
                stat = path.stat()
                if not stat.st_size:
                    continue
                token = identifier(f"{member}:{path}:{stamp}:{stat.st_mtime_ns}:{stat.st_size}:{meta['taskId']}")
                revision = identifier(f"{token}:{stat.st_ino}:{receipt_id}")
                seen.add(meta["taskId"])
                if files is not None:
                    files[token] = path, member, (stat.st_size, stat.st_mtime_ns, stat.st_ino), revision
                yield token, path, dict(**meta, provider="即梦", kind="video", key=token, task=member,
                                        batch=batch, stamp=stat.st_mtime, sourceRevision=revision)
            except (OSError, RuntimeError):
                continue


class Inbox:
    """Cache only path lookups for range reads. Recheck receipts before any project write."""

    def __init__(self):
        self.by_project = {}

    def resolve(self, catalog, project, token, revision=""):
        hit = self.by_project.get(project, {}).get(token)
        if hit:
            path, member, stamp, current = hit
            if revision and revision != current:
                return None
            try:
                base = split_key(project)[0]
                if (base in catalog.roots and member in catalog.groups[catalog.roots[base]]
                        and member not in catalog.trashed and path.is_file()
                        and path.resolve() == path and file_stamp(path) == stamp):
                    return path
            except (OSError, RuntimeError):
                return None
            return None
        return next((path for key, path, row in historical(catalog, project)
                     if key == token and (not revision or row["sourceRevision"] == revision)), None)

    def index(self, doc, catalog, key, digest, since):
        files = {}
        entries = list(historical(catalog, key, files=files))
        # Keep stable keys used in saved feedback. The polling cursor also
        # changes for atomic replacements with preserved mtime and length.
        cursor = identifier(digest + "".join(row["sourceRevision"] for _, _, row in entries))
        self.by_project[key] = files
        if cursor == since:
            return {"unchanged": True}
        rows = [dict(assetId=asset_id, kind=asset["type"], label=Path(asset["src"]).name,
                     duration=asset.get("duration")) for asset_id,asset in doc.get("assets",{}).items()]
        history = sorted((r for _, _, r in entries), key=lambda r:r["stamp"], reverse=True)
        if any(r.get("nodes") for r in history):
            from .story_provenance import Sources
            sources = Sources(catalog, key)
            for r in history:
                if r.get("nodes"):
                    r["refs"] = sources.refs(r)
        tracks = [{k:row.get(k) for k in ("id","assetId","comment","dur","group","enabled")} |
                  {"start":row.get("start",0)} for row in doc.get("audio",{}).get("tracks",[])]
        return dict(assets=rows, history=history, tracks=tracks, cursor=cursor, fingerprint=digest)


def prepare(doc, root, files, *, materials=None):
    """Validate all results first. The returned patch commits assets and jobs in one undo step."""
    if not isinstance(files,list) or not 1<=len(files)<=128:
        raise ValueError("需要 1–128 个结果")
    root=Path(root).resolve()
    tasks={v["taskId"]:v for s in doc.get("story",[]) for v in s.get("takes",[]) if v.get("taskId")}
    if materials is not None:
        tasks={job["taskId"]:job for job in materials["draw"]}
    assets=dict(doc.get("assets",{}))
    copies={}
    edits=[]
    for item in files:
        if not isinstance(item,dict) or set(item)!={"taskId","file"} or item["taskId"] not in tasks:
            raise ValueError("请先登记任务，再传 taskId、file")
        task=tasks.pop(item["taskId"])
        source=Path(item["file"]).resolve(strict=True)
        stat=source.stat()
        if not source.is_file() or stat.st_size>1024**3:
            raise ValueError("素材需为 1 GB 以内的本地文件")
        _,kind=import_name(source.name)
        digest = fingerprint(source)
        asset_id="story-"+digest[:32]
        relative=f"assets/story/{digest}{source.suffix.lower()}"
        target=root/relative
        if target.resolve()!=target:
            raise ValueError("素材目录不能使用链接")
        if asset_id in assets and assets[asset_id]["src"]!=relative:
            raise ValueError("素材编号冲突")
        if asset_id not in assets:
            assets[asset_id]=probe_import(source,kind,relative).model_dump(exclude_none=True)
        copies[target]=(source,digest)
        if materials is not None:
            from .story_materials import candidate
            edits.append(candidate(doc, materials, task, asset_id, kind, root))
        else:
            edits.append(dict(op="storyResult",taskId=item["taskId"],assetId=asset_id))
    updated,operations,_,_=compile_edits({**doc,"assets":assets},edits)
    if assets!=doc.get("assets",{}):
        operations.insert(0,dict(op="replace" if "assets" in doc else "add",path="/assets",value=assets))
    return updated,operations,copies,edits


def copy_results(copies):
    def verify(target, digest):
        if target.resolve() != target or file_digest(target) != digest:
            raise ValueError("已归档的素材内容发生变化")

    for target,(source,digest) in copies.items():
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.resolve()!=target:
            raise ValueError("无效的素材目录")
        if target.exists():
            verify(target, digest)
            continue
        temp=target.with_name(uuid4().hex+".part")
        try:
            with source.open("rb") as src,temp.open("xb") as dst:
                shutil.copyfileobj(src,dst)
            if file_digest(temp) != digest:
                raise ValueError("复制时原始文件发生变化")
            try:
                publish_new(temp, target)
            except FileExistsError:
                # Another version may have registered the same plate meanwhile.
                verify(target, digest)
        finally:
            temp.unlink(missing_ok=True)


def attach(doc,root,shot,asset_id,entry,purpose):
    if purpose not in ("picture","reference","audio"):
        raise ValueError("无效素材用途")
    if entry:
        path,record=entry
        registered = [(s,t) for s in doc.get("story",[]) for t in s.get("takes",[])
                      if record["taskId"] in (t.get("taskId"),t.get("submitId"))]
        if registered:
            original, take = registered[0]
            if original["id"] != shot or take.get("purpose","picture") != purpose or not take.get("taskId"):
                raise ValueError("该任务已归属另一镜头或用途，请刷新后核对")
            _, ops, copies, _ = prepare(doc, root, [dict(taskId=take["taskId"],file=path)])
            return ops,copies,take["id"]
        take=dict(id="archive-"+record["key"],label=record["label"],taskId=record["taskId"],
                  batch=record["batch"], provider="即梦",prompt=record["prompt"],purpose=purpose,status="pending",
                  model=record.get("model",""),ratio=record.get("ratio",""))
        task=take["taskId"]
        draft,_,_,_=compile_edits(doc,[dict(op="storyTake",shot=shot,take=take)])
        updated,ops,copies,_=prepare(draft,root,[dict(taskId=task,file=path)])
        # The draft exists only in memory. The story addition and result are one atomic patch.
        ops=[op for op in ops if op["path"]!="/story"]
        for name in ("story","storyFollowTimeline"):
            if name in updated and updated[name]!=doc.get(name):
                ops.append(dict(op="replace" if name in doc else "add",path="/"+name,value=updated[name]))
        return ops,copies,take["id"]
    asset=doc["assets"][asset_id]
    resolve_asset(root,asset["src"])
    take=dict(id="library-"+identifier(asset_id+purpose),label=Path(asset["src"]).stem[:180],
              assetId=asset_id,purpose=purpose)
    _,ops,_,_=compile_edits(doc,[dict(op="storyTake",shot=shot,take=take)])
    return ops,{},take["id"]
