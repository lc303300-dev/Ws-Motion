"""Private, offline video inventories. Each scan covers one complete source tree."""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VIDEO = set(".mp4 .mov .m4v .mkv .avi .webm .mpg .mpeg .ts .mts .m2ts .flv .wmv .3gp .mxf .vob .ogv".split())


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def guard(path):
    """Reject redirects even in an ancestor, or at a dangling output link."""
    if path.drive.startswith("\\\\"):
        raise ValueError("只接受本地路径")
    for part in (*reversed(path.parents), path):
        try:
            if linked(part.lstat()):
                raise ValueError("根路径及批次文件不能经过链接或重解析点")
        except FileNotFoundError:
            break


def videos(path):
    info = path.lstat()
    if linked(info):
        return
    if stat.S_ISDIR(info.st_mode):
        for child in sorted(path.iterdir(), key=lambda p: p.name):
            yield from videos(child)
    elif stat.S_ISREG(info.st_mode) and path.suffix.lower() in VIDEO:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = path.lstat()
        if (info.st_ino, info.st_size, info.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError("扫描期间文件发生变化，请重试")
        yield path, digest, info.st_size


def inventory(batch, source, previous):
    source = Path(os.path.abspath(source))
    guard(source)
    base = source if source.is_dir() else source.parent
    # Keep absent records as tombstones. The order is the permanent allocation log.
    records = {}
    for n, row in enumerate(previous, 1):
        sha = row["sha256"]
        if row["id"] != f"{batch}-{n:04d}" or not re.fullmatch("[0-9a-f]{64}", sha) or sha in records:
            raise ValueError("清单编号或摘要异常")
        records[sha] = dict(row, paths=[])
    for path, sha, size in videos(source):
        if sha not in records:
            records[sha] = dict(id=f"{batch}-{len(records)+1:04d}", sha256=sha, bytes=size, paths=[])
        if records[sha]["bytes"] != size:
            raise ValueError("清单文件大小异常")
        records[sha]["paths"].append(path.relative_to(base).as_posix())
    if not any(row["paths"] for row in records.values()):
        raise ValueError("未找到可用视频，未更新批次")
    return dict(version=1, batch=batch, source=str(source), items=list(records.values()))


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 中存在重复字段")
    return obj


def read(path, batch):
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(obj, dict) or obj.get("version") != 1 or obj.get("batch") != batch:
        raise ValueError("批次号或版本不匹配")
    return obj


def save(changes):
    # Stage both files before replacing either one, in the same private directory.
    staged = {}
    replaced = {}
    try:
        for path, obj in changes.items():
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
                staged[path] = Path(stream.name)
                json.dump(obj, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
        for path, temp in staged.items():
            previous = path.read_bytes() if path.exists() else None
            temp.replace(path)
            replaced[path] = previous
    except OSError:
        # A locked plan must not leave the machine-generated manifest ahead of it.
        for path, previous in replaced.items():
            if previous is None:
                path.unlink()
            else:
                with staged[path].open("xb") as backup:
                    backup.write(previous)
                staged[path].replace(path)
        raise
    finally:
        for temp in staged.values():
            temp.unlink(missing_ok=True)


def seal(manifest, plan):
    def checksum(obj):
        data = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    return dict(version=1, batch=manifest["batch"], manifestSha256=checksum(manifest), planSha256=checksum(plan))


def stage(folder, current, slug, only=None):
    """Build a reviewed candidate only. Never modify an installed guide or ship source records."""
    if not current["frozen"] or not isinstance(slug,str) or not re.fullmatch("[a-z0-9][a-z0-9-]{0,31}",slug):
        raise ValueError("先冻结批次，公开分册名用 1–32 位小写字母、数字或短横线")
    if __package__ in ("",None):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from motionforge.experience import load
    from motionforge.experience_check import validate_pack
    name = "av-pack-"+slug
    candidate = folder/"staging"/(name+".guide.json")
    guard(candidate)
    topics = {}
    data = dict(meta=dict(entry=name+"/index",optional=True,version=1),
                index=dict(base=name+"/",topics=topics))
    public_ids = set()
    pending = []
    available = {item["id"] for item in current["items"] if item["paths"]}
    if only is not None and (not isinstance(only,list) or not only or not all(isinstance(i,str) for i in only)
                             or len(set(only))!=len(only) or not set(only)<=available):
        raise ValueError("only 需要当前清单内不重复、未缺失的研究编号")
    selected = available if only is None else set(only)
    for item in current["items"]:
        if item["id"] not in selected:
            continue
        record = folder/"reviews"/(item["id"]+".json")
        guard(record)
        review = load(record) if record.is_file() else {}
        if review.get("review") != "approved":
            pending.append(item["id"])
            continue
        if review.get("id") != item["id"] or review.get("sha256") != item["sha256"]:
            raise ValueError("审定记录与源文件不符 "+item["id"])
        public = review["public"]
        code = public["id"]
        if (not isinstance(code,str) or not re.fullmatch(r"R[0-9]{3,8}", code)
                or int(code[1:]) <= 81 or code != f"R{int(code[1:]):03d}" or code in public_ids):
            raise ValueError("公开号重复或不属于新增案例")
        public_ids.add(code)
        if not isinstance(public["decisions"],list) or not public["decisions"]:
            raise ValueError("缺少已审定的决策")
        for row in public["decisions"]:
            key = row["key"]
            if not isinstance(key,str) or not re.fullmatch("[a-z][a-z0-9-]{0,47}", key) or key in ("meta","index"):
                raise ValueError("公开决策键不合法")
            shared = {k:row[k] for k in ("when","try","avoid","check")}
            entry = data.setdefault(key,dict(**shared,obs={}))
            if (topics.setdefault(key,row["terms"]) != row["terms"]
                    or any(entry[k] != v for k,v in shared.items()) or code in entry["obs"]):
                raise ValueError("同一决策的说明冲突或案例重复 "+key)
            entry["obs"][code] = row["observed"]
    if not public_ids:
        raise ValueError("尚无带公开摘要的已审定记录")
    validate_pack(name,data)
    guides = ROOT/"knowledge/guides"
    for file in sorted(guides.glob("av-pack-*.guide.json")):
        if file.name == candidate.name or public_ids.intersection(
                validate_pack(file.name.removesuffix(".guide.json"),load(file))):
            raise ValueError("分册或公开号已存在，请先核对正式库")
    exposed = json.dumps(data,ensure_ascii=False).casefold()
    for item in current["items"]:
        if item["id"].casefold() in exposed or any(
                Path(p).name.casefold() in exposed or
                (len(Path(p).stem)>=6 and Path(p).stem.casefold() in exposed) for p in item["paths"]):
            raise ValueError("公开摘要疑似含研究编号或源文件名，请复核")
    guard(candidate)
    candidate.parent.mkdir(parents=True, exist_ok=True)
    save({candidate:data})
    return dict(ok=True, pack=name, file="staging/"+candidate.name, approved=len(public_ids),
                decisions=len(topics), pending=len(pending), firstPending=pending[:5],
                excluded=len(available-selected), installed=False)


def run(action, batch, source=None, *, slug=None, only=None):
    if not re.fullmatch(r"\w[\w-]{0,63}", batch) or Path(batch).is_reserved():
        raise ValueError("批次号仅可用字母、数字、下划线和短横线，最长 64 字")
    folder = ROOT / "outputs" / "reference-studies" / batch
    manifest, plan, freeze = (folder / f"{name}.json" for name in ("manifest", "plan", "freeze"))
    for path in (manifest, plan, freeze):
        guard(path)
    exists = manifest.exists()
    if exists != plan.exists() or (not exists and (action != "scan" or freeze.exists())):
        raise ValueError("缺少清单或计划，请核对批次")
    old = read(manifest, batch) if exists else dict(items=[])
    previous = old["items"]
    research = read(plan, batch) if exists else dict(version=1, batch=batch, questions=[], measurements={}, items={})
    notes = research["items"]
    if not isinstance(notes, dict) or set(notes) != {row["id"] for row in previous}:
        raise ValueError("计划与清单编号不匹配")
    if not all(isinstance(note, dict) for note in notes.values()):
        raise ValueError("每个编号的计划应是 JSON 对象")
    frozen = freeze.exists()
    if frozen != old.get("frozen", False):
        raise ValueError("冻结记录不完整")
    if frozen and read(freeze, batch) != seal(old, research):
        raise ValueError("冻结后清单或计划已变动")
    if action != "scan":
        source = old["source"]
    elif frozen and os.path.abspath(source) != old["source"]:
        raise ValueError("已冻结，不能更换来源")

    current = inventory(batch, source, previous)
    current["frozen"] = frozen
    for path in (manifest, plan, freeze):
        guard(path)
    if (manifest.exists() != exists or plan.exists() != exists or freeze.exists() != frozen
            or exists and (read(manifest, batch) != old or read(plan, batch) != research)
            or frozen and read(freeze, batch) != seal(old, research)):
        raise ValueError("扫描期间批次发生变化，请重试")
    if action == "scan" and not frozen:
        new_rows = current["items"][len(previous):]
        for row in new_rows:
            notes[row["id"]] = dict(reviewed=None, group="", similarityGroup="")
        if current != old:
            folder.mkdir(parents=True, exist_ok=True)
            changes = {manifest: current}
            if new_rows:
                changes[plan] = research
            save(changes)
    elif current != old:
        raise ValueError("视频内容或路径与清单不一致")
    elif action == "freeze" and not frozen:
        current["frozen"] = True
        save({freeze: seal(current, research), manifest: current})

    if action == "stage":
        return stage(folder,current,slug,only)
    items = current["items"]
    files = sum(len(row["paths"]) for row in items)
    unique = sum(bool(row["paths"]) for row in items)
    return dict(ok=True, batch=batch, files=files, unique=unique, duplicates=files-unique,
                missing=len(items)-unique, frozen=current["frozen"])


def main(argv=None):
    parser = argparse.ArgumentParser(description="本地视频研究批次清单，仅读文件字节，不解码")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in (("scan", "按完整来源更新批次"), ("freeze", "核对并冻结清单和计划"),
                              ("check", "重新计算摘要并核对批次"), ("stage", "生成审定分册候选，不发布")):
        command = commands.add_parser(action, help=help_text)
        command.add_argument("batch")
        if action == "scan":
            command.add_argument("source", help="本地目录或单个视频文件")
        elif action == "stage":
            command.add_argument("--only",nargs="+",help="只组合选定的批次编号，仍核对完整冻结清单")
            command.add_argument("slug", help="公开分册名，如 spatial-cues")
    args = parser.parse_args(argv)
    try:
        summary = run(**vars(args))
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else "文件不可访问或批次数据格式错误"
        print(json.dumps(dict(ok=False, error=message), ensure_ascii=False))
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
