"""Single-version local packaging, with readback before atomic publication."""
import hashlib
import json
import shutil
import tempfile
import zipfile
import zlib
from pathlib import Path

from motionforge.io import file_digest, file_version, publish_new, regular_file
from motionforge.versions import Library, delivery_for, split_key, task_projects, versions
from .contract import parse_snapshot
from .project import EXTRACTOR, dump, project_snapshot, token

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "wsdata_local_1"
FULL = "wsdata_local_2"
RICH = "wsdata_local_3"
MAX_JSON = 64 * 1024**2


def local(path, root):
    if not path.is_relative_to(root) or path.resolve() != path or not regular_file(path.lstat()):
        raise ValueError("仅支持工作区内的普通文件")
    return path


def selected(tasks, key, movie):
    base, name = split_key(key)
    paths = task_projects(tasks)
    catalog = Library(tasks, paths)
    if not key or base not in paths or key in catalog.trashed or base in catalog.trash_errors:
        raise ValueError("需要一个可用的 Studio 工程或版本 ID")
    spec = dict(versions(paths[base])).get(name)
    if not spec or (not name and key != base):
        raise ValueError("版本无效")
    local(spec, tasks)
    src = None
    if movie is not None:
        if (not movie or any(c in movie for c in '/\\:') or Path(movie).name != movie
                or Path(movie).suffix.lower() != ".mp4"):
            raise ValueError("--movie 仅接受本版本交付目录下一个 MP4 文件名")
        src = local(delivery_for(spec) / movie, tasks)
    return spec, catalog.roots[base], src


def summary(snap):
    return dict(snapshot=snap.snapshot, assets=len(snap.assets), shots=len(snap.shots),
                placements=len(snap.placements), samples=len(snap.samples), gaps=snap.gaps)


def compact_read(z, name):
    if z.getinfo(name).file_size > MAX_JSON:
        raise ValueError("JSON 超出限制")
    return z.read(name)


def check_detail(detail, snap):
    if detail.get("profile") != "parameters_v1" or detail["snapshot"] != snap.snapshot:
        raise ValueError("参数文件与快照不匹配")
    aids = {a.id for a in snap.assets}
    comps = detail["compositions"]
    cids = {c["id"] for c in comps}
    if len(cids) != len(comps) or sum(c["main"] for c in comps) != 1:
        raise ValueError("主合成缺失或 ID 冲突")
    for c in comps:
        rows = {r["id"]: r for r in c["layers"]}
        if len(rows) != len(c["layers"]):
            raise ValueError("重复图层")
        for r in rows.values():
            if ("asset" in r and r["asset"] not in aids or "child" in r and r["child"] not in cids
                    or "parent" in r and r["parent"] not in rows):
                raise ValueError("图层关联缺失")
        if c["main"] and any(rows.get(p.id, {}).get("asset") != p.asset for p in snap.placements):
            raise ValueError("素材使用实例与主合成不匹配")
    if any(t["asset"] not in aids for t in detail["audio"]):
        raise ValueError("音轨素材缺失")


def verify(path, *, root=ROOT, expected_id=None):
    path = Path(path).absolute()
    local(path, root)
    try:
        with zipfile.ZipFile(path) as z:
            if len(z.namelist())<3 or len(set(z.namelist())) != len(z.namelist()):
                raise ValueError("文件个数异常")
            manifest = json.loads(compact_read(z, "manifest.json"))
            if manifest["format"] not in (FORMAT, FULL, RICH):
                raise ValueError("不支持的数据包版本")
            if expected_id and manifest["package_id"] != expected_id:
                raise ValueError("包标识与当前输入不匹配")
            snap = parse_snapshot(compact_read(z,"snapshot.json"))
            if (snap.extractor != EXTRACTOR or snap.scope != "internal_statistics"
                    or manifest["snapshot"] != snap.snapshot or len(snap.samples)>1):
                raise ValueError("快照信息不匹配")
            expected = {"snapshot.json", "parameters.json"}
            extra = {}
            if manifest["format"] in (FULL, RICH):
                from .professional import Professional
                expected.add("professional.json")
                pro = Professional.model_validate_json(compact_read(z,"professional.json"))
                pro.check(snap)
                mode = manifest["video_source"]
                if not snap.samples or mode not in ("timeline","delivery"):
                    raise ValueError("缺少视频代理")
                if mode == "timeline":
                    if (snap.samples[0].target != snap.snapshot or snap.outputs
                            or manifest["media"]["frames"] != snap.frame_count):
                        raise ValueError("时间线代理范围不匹配")
                elif not snap.outputs:
                    raise ValueError("交付物关联缺失")
                extra = dict(**pro.counts(), unredacted=True, videoSource=mode)
            if snap.samples:
                m = snap.samples[0]
                media_name = "media/" + m.id + ".mp4"
                expected.add(media_name)
                is_timeline = extra.get("videoSource") == "timeline"
                if (m.role != "proxy" or m.audio != "withheld"
                        or (not is_timeline and (len(snap.outputs)!=1 or m.target != snap.outputs[0].id))
                        or z.getinfo(media_name).compress_type != zipfile.ZIP_STORED):
                    raise ValueError("代理关联不匹配")
            elif manifest["media"] is not None or snap.outputs:
                raise ValueError("附件缺失")
            detail = json.loads(compact_read(z,"parameters.json"))
            if manifest["format"] == RICH:
                from . import evidence
                expected.add("evidence.json")
                research = json.loads(compact_read(z,"evidence.json"))
                expected.update(evidence.validate(research,snap,pro,detail,z))
                extra["evidence"] = evidence.counts(research)
            if set(manifest["files"]) != expected or set(z.namelist()) != expected | {"manifest.json"}:
                raise ValueError("数据包目录不匹配")
            for name in expected:
                with z.open(name) as member:
                    digest = hashlib.file_digest(member,"sha256").hexdigest()
                if manifest["files"][name] != {"size":z.getinfo(name).file_size,"sha256":digest}:
                    raise ValueError("附件摘要不匹配")
            check_detail(detail, snap)
            if snap.samples:
                from .media import readback
                with z.open(media_name) as member:
                    actual = readback(member)
                if actual != manifest["media"] or list(m.size) != actual["size"]:
                    raise ValueError("代理帧数、时间戳或画布回读不匹配")
            return dict(ok=True, package=str(path), packageId=manifest["package_id"], bytes=path.stat().st_size,
                        media=manifest["media"], **extra, **summary(snap))
    except (zipfile.BadZipFile, KeyError, IndexError, TypeError, AttributeError, EOFError,
            RuntimeError, ValueError, OSError, zlib.error) as exc:
        raise ValueError("WsData 包损坏、引用不完整或格式不兼容") from exc


def write(path, snap, detail, proxy, media, package_id, pro=None, mode=None, research=None):
    files = {}
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as z:
        contents = {"snapshot.json":snap.model_dump_json().encode("utf-8"), "parameters.json":dump(detail)}
        if pro is not None:
            contents["professional.json"] = pro.model_dump_json().encode("utf-8")
        if research is not None:
            contents["evidence.json"] = dump(research[0])
            contents.update(research[1])
        for name, data in contents.items():
            files[name] = dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())
            z.writestr(name, data)
        if media:
            name = "media/" + snap.samples[0].id + ".mp4"
            files[name] = dict(size=proxy.stat().st_size, sha256=file_digest(proxy))
            z.write(proxy, name, compress_type=zipfile.ZIP_STORED)
        z.writestr("manifest.json",dump(dict(format=RICH if research else FULL if pro is not None else FORMAT,
                                             package_id=package_id, video_source=mode,
                                             snapshot=snap.snapshot, media=media, files=files)))


def video_copy(path, *, root=ROOT):
    path = local(Path(path).absolute(), root)
    if path.suffix != ".wsdata":
        raise ValueError("请指定 .wsdata 归档包")
    initial = file_version(path.stat())
    result = verify(path, root=root)
    if not result["media"]:
        raise ValueError("该包没有视频代理")
    target = path.with_suffix(".mp4")
    with zipfile.ZipFile(path) as z:
        manifest = json.loads(compact_read(z, "manifest.json"))
        name = next(n for n in manifest["files"] if n.endswith(".mp4"))
        digest = manifest["files"][name]["sha256"]
        if target.exists():
            if file_digest(local(target,root)) != digest:
                raise ValueError("同名视频内容不同，已保留原文件")
            action = "reused"
        else:
            with tempfile.TemporaryDirectory(dir=target.parent) as folder:
                pending = Path(folder)/"copy.mp4"
                with z.open(name) as source, pending.open("xb") as output:
                    shutil.copyfileobj(source, output)
                if initial != file_version(path.stat()) or file_digest(pending) != digest:
                    raise ValueError("归档或视频已变化")
                publish_new(pending,target)
            action = "copied"
    return dict(ok=True, action=action, video=str(target), media=result["media"])


def process(key, movie=None, edge=960, *, create=False, root=ROOT, structure_only=False,
            outcome="unknown", evidence_id=None, local_only=False, planned_id=None):
    from . import evidence
    decision = evidence.decision(outcome, evidence_id)
    tasks = root/"tasks"
    spec, family, src = selected(tasks, key, movie)
    if structure_only and (movie is not None or evidence_id):
        raise ValueError("纯结构归档不接受视频或验收记录")
    paths = [spec] + ([src] if src else [])
    def stamps():
        return [file_version(local(p,tasks).stat()) for p in paths]

    before = stamps()
    digest = file_digest(spec)
    source = file_digest(src) if src else None
    pro = mode = None
    if not structure_only:
        from .professional import collect
        from .media import timeline_inputs
        pro = collect(spec,key,tasks,family,digest)
        mode = "delivery" if src else "timeline"
        if not src:
            timeline, deps = timeline_inputs(spec)
            paths.extend(deps)
            before.extend(file_version(local(p,tasks).stat()) for p in deps)
            source = token("inputs",before[1:])
    folder = root/"outputs"/"wsdata"
    if local_only:
        # Publish outside the startup scan, even if Studio starts during creation.
        folder = folder/"local"
    if folder.resolve() != folder:
        raise ValueError("归档目录不能为链接")
    package_id = token("pkg", FORMAT, EXTRACTOR, family, key, digest, source, edge if src else 0)
    if pro is not None:
        sources = evidence.inputs(spec,key,tasks,family)
        source_stamps = evidence.stamps(sources)
        package_id = token("pkg",RICH,EXTRACTOR,family,key,digest,source,edge,mode,pro.model_dump(),
                           source_stamps,decision)
    target = folder/(package_id+".wsdata")
    if planned_id is not None and planned_id != package_id:
        raise ValueError("归档范围发生变化，请重新扫描")
    def unchanged():
        if before != stamps() or file_digest(spec) != digest:
            raise ValueError("工程或媒体在处理中发生变化，请重新归档")
        if pro is not None and pro != collect(spec,key,tasks,family,digest):
            raise ValueError("审阅记录已变化，请重新归档")
        if pro is not None and source_stamps != evidence.stamps(evidence.inputs(spec,key,tasks,family)):
            raise ValueError("取证素材已变化，请重新归档")

    def reused():
        version = file_version(local(target, root).stat())
        checked = verify(target, root=root, expected_id=package_id)
        if checked["snapshot"] != token("s", token("v", key), digest):
            raise ValueError("已有包与目标工程不一致")
        checksum = file_digest(target)
        if file_version(local(target, root).stat()) != version:
            raise ValueError("已有包在复核时发生变化")
        unchanged()
        return dict(checked, action="reused", sha256=checksum)

    if not create:
        snap, _ = project_snapshot(spec,key,tasks,family,digest)
        unchanged()
        result = summary(snap)
        if pro is not None:
            result["gaps"].pop("visual")
            result["gaps"].pop("free_text")
            if src:
                result["gaps"]["delivery_alignment"] = "unknown"
            result.update(**pro.counts(),unredacted=True,videoSource=mode,frames=snap.frame_count)
            result.update(evidenceInputs=len(sources), outcome=outcome)
            if evidence_id:
                result["gaps"].pop("outcome")
            result["samples"] = 1
        return dict(ok=True, action="plan", exists=target.is_file(), package=str(target),
                    requestedProxyEdge=edge if not structure_only else None, **result)
    if target.exists():
        return reused()
    folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder,prefix=".building-") as temp:
        pending, proxy = Path(temp)/"pending.wsdata", Path(temp)/"video.mp4"
        media = None
        if src:
            from .media import transcode
            media = transcode(src, proxy, edge)
        elif mode=="timeline":
            from .media import render_timeline
            media = render_timeline(spec,timeline,proxy,edge)
        snap, detail = project_snapshot(spec,key,tasks,family,digest,source,media)
        research = None
        if pro is not None:
            snap.gaps.pop("free_text")
            if evidence_id:
                snap.gaps.pop("outcome")
            if mode == "timeline":
                snap.outputs.clear()
                snap.samples[0].target = snap.snapshot
                snap.gaps.pop("delivery_alignment")
            research = evidence.build(snap,pro,detail,sources,decision)
        write(pending, snap, detail, proxy, media, package_id, pro, mode,research)
        checked = verify(pending,root=root,expected_id=package_id)
        checksum = file_digest(pending)
        unchanged()
        if src and file_digest(src) != source:
            raise ValueError("源视频在处理中发生变化")
        try:
            publish_new(pending,target)
        except FileExistsError:
            return reused()
        return dict(checked, package=str(target), action="created", sha256=checksum)
