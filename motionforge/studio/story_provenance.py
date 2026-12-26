"""Join video takes to original local Dreamina submissions without modifying the timeline.

Explicit links support older edits that baked, cropped or combined submitted clips.
A mismatched file, missing receipt or ambiguous ID never falls back to a matching title.
"""
import json
from functools import lru_cache
from pathlib import Path

from motionforge.schema.project import resolve_asset
from motionforge.versions import split_key
from .media_import import import_name
from .story_library import historical, identifier
from .story_trace import file_digest


@lru_cache(maxsize=1024)
def _digest(path, stamp, size):
    return file_digest(path)


def fingerprint(path):
    stat = path.stat()
    return _digest(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=64)
def _links(path, stamp, size):
    if size > 2 * 1024**2:
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    return value if isinstance(value, dict) and value.get("schema") == 1 else {}


def _members(catalog, key):
    base = split_key(key)[0]
    if base not in catalog.roots or base == ".":
        return {}
    return {k: catalog.paths[k].parent.parent for k in catalog.groups[catalog.roots[base]]
            if k not in catalog.trashed}


def _manifests(members):
    for key, root in members.items():
        path = root/"02-work/story-links.json"
        try:
            if path.is_file() and path.resolve() == path:
                stat = path.stat()
                yield key, _links(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, RuntimeError, ValueError):
            continue


def _reference(members, owner, record, only=None):
    if not isinstance(record, dict):
        return None
    root = members.get(owner)
    name, expected = record.get("file"), record.get("sha256")
    if not root or not isinstance(name, str) or not isinstance(expected, str):
        return None
    rel = Path(name)
    if (not rel.parts or rel.parts[0] not in {"01-ref", "02-work", "04-deliver", "project"}
            or rel.drive or ".." in rel.parts or ":" in name):
        return None
    path = root / rel
    token = identifier(f"{owner}:{rel}:{expected}")
    if only is not None and token != only:
        return None
    try:
        _, kind = import_name(path.name)
        if not path.is_file() or path.resolve() != path or fingerprint(path) != expected:
            return None
        return path, dict(key=token, label=path.name, kind=kind)
    except (OSError, ValueError, RuntimeError):
        return None


def _asset_id(digest):
    return "story-" + digest[:32]


class Sources:
    """One small index per read. Media URLs are opaque and project-scoped."""

    def __init__(self, catalog, project, *, only=None):
        self.only = only
        self.clips, self.nodes, self.files = {}, {}, {}
        self.sizes = set()
        self.categories = {}
        members = _members(catalog, project)
        for key, manifest in _manifests(members):
            refs = manifest.get("references")
            if isinstance(refs, list):
                for ref in refs:
                    self.add(members, key, ref)
            clips = manifest.get("clips")
            if isinstance(clips, list):
                for clip in clips:
                    if not isinstance(clip, dict) or not isinstance(clip.get("sha256"), str):
                        continue
                    ids = clip.get("submissions", [])
                    stills = clip.get("stills", [])
                    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or not isinstance(stills, list):
                        continue
                    refs = [v for row in stills if (v := self.add(members, key, row))]
                    self.sizes.add(clip.get("size") if type(clip.get("size")) is int else None)
                    self.clips[clip["sha256"]] = dict(ids=ids, refs=refs)

    def add(self, members, key, row):
        if not isinstance(row, dict):
            return None
        owner = row.get("task", key)
        if not isinstance(owner, str):
            return None
        hit = _reference(members, owner, row, self.only)
        if not hit:
            return None
        path, ref = hit
        self.files[ref["key"]] = path
        if ref["kind"] == "image" and row.get("category") in ("character", "scene", "prop", "shot"):
            self.categories[ref["key"]] = ref["category"] = row["category"]
            ref["originalAssetId"] = _asset_id(row["sha256"])
        node = row.get("node")
        if isinstance(node, str) and node:
            ref["nodeId"] = node
            self.nodes[(owner, node)] = ref
        return ref

    def refs(self, record):
        return [self.nodes.get((record["task"], node), dict(nodeId=node, label=node, missing=True))
                for node in record.get("nodes", [])]

    def apply(self, catalog, key, root, doc, shots):
        records = {record["taskId"]: record for _, _, record in historical(catalog, key)}
        for shot in shots:
            for take in shot["takes"]:
                task = take.get("submitId") or take.get("taskId")
                clip = None
                if task in records:
                    clip = dict(ids=[task], refs=[])
                elif not task and self.clips and take.get("assetId"):
                    try:
                        path = resolve_asset(root, doc["assets"][take["assetId"]]["src"])
                        if None in self.sizes or path.stat().st_size in self.sizes:
                            clip = self.clips.get(fingerprint(path))
                    except (ValueError, OSError, RuntimeError):
                        pass
                if not clip:
                    continue
                submissions = []
                for submission in clip["ids"]:
                    row = records.get(submission)
                    if not row:
                        continue
                    refs = self.refs(row)
                    local = {r["nodeId"]: r for r in take["refs"] if r.get("nodeId")}
                    refs = [local.get(r["nodeId"], r) for r in refs] if refs else take["refs"]
                    submissions.append(dict(taskId=submission, label=row["label"], prompt=row["prompt"],
                                            refs=refs, sourceKey=row["key"]))
                if submissions:
                    take["submissions"] = submissions
                if clip["refs"]:
                    take["compositeRefs"] = clip["refs"]


def cards(doc):
    """The picker needs active cards and warnings for old media that is still visible."""
    result = []
    bound = set()
    for shot in doc.get("story", []):
        for take in shot.get("takes", []):
            bound.update(ref["assetId"] for ref in take.get("refs", []))
            if take.get("purpose", "picture") != "picture" and take.get("assetId"):
                bound.add(take["assetId"])
    for ep in doc.get("drama", []):
        registered = {c["assetId"] for c in ep.get("materials", []) if c.get("assetId")}
        for c in ep.get("materials", []):
            common = dict(id=c["id"], episode=ep["name"], name=c["name"], category=c["kind"])
            if c.get("assetId"):
                result.append(dict(common, assetId=c["assetId"], kind=doc["assets"][c["assetId"]]["type"],
                                   disabled=c.get("disabled", False)))
            elif c["id"].startswith("linked-"):
                result.append(dict(common, assetId=None, kind="image", disabled=True))
            for old in c.get("candidates", []):
                if old["assetId"] in bound and old["assetId"] not in registered:
                    result.append(dict(common, assetId=old["assetId"], kind=doc["assets"][old["assetId"]]["type"],
                                       disabled=True, replaced=True))
    return result


def review_links(context, store, catalog, key, shot, take, body):
    """Resolve the user's @ mentions again in the locked project, never from client file paths."""
    doc = store.document
    available = {r["assetId"]: r for r in shot["resources"] if r.get("assetId")}
    allowed = [r for r in cards(doc) if not shot["episode"] or r["episode"] == shot["episode"]]
    disabled = {r["assetId"] for r in allowed if r["disabled"]} - {
        r["assetId"] for r in allowed if not r["disabled"]}
    archived = {r["id"][7:]: r for r in allowed if r["id"].startswith("linked-") and not r.get("replaced")}
    for ref in allowed:
        if not ref["disabled"]:
            available[ref["assetId"]] = ref
    sources = Sources(catalog, key)
    sources.apply(catalog, key, store.path.parent, doc, [shot])
    current = take or {}
    if body.sourceTask:
        current = next((s for s in current.get("submissions", []) if s["taskId"] == body.sourceTask), None)
        if not current:
            raise ValueError("提交记录有变化，请切回对应版本再试。")
        context["submission"] = current
    for ref in current.get("refs", []) or current.get("compositeRefs", []):
        if not ref.get("missing"):
            linked_card = archived.get(ref.get("key"))
            if linked_card and (linked_card["disabled"] or linked_card["assetId"] != ref.get("originalAssetId")):
                disabled.add(ref["key"])
            available[ref.get("assetId") or ref.get("key")] = ref
    linked = []
    for m in body.mentions:
        ref = available.get(m.key)
        if not ref or m.key in disabled or m.token not in body.text or not m.token.startswith("@"):
            raise ValueError(f"{m.token} 已停用或来源有变化，请重新选择。")
        if m.key in sources.files:
            path = sources.files[m.key]
            linked.append(dict(token=m.token, key=m.key, reference=str(path), kind=ref["kind"]))
        else:
            context["sources"][m.key] = store.project.assets[m.key].src
            linked.append(dict(token=m.token, assetId=m.key, kind=ref["kind"]))
    if linked:
        context["mentions"] = linked


def adopt(index, doc, root, edits, episode):
    """Copy only a user-chosen verified source to an editable project card."""
    from .media_import import probe_import
    copies, assets = {}, dict(doc.get("assets", {}))
    episode_record = next((e for e in doc.get("drama", []) if e["name"] == episode), {})
    existing = {c["id"] for c in episode_record.get("materials", [])}
    for edit in edits:
        if "fromReference" not in edit:
            continue
        token = edit.pop("fromReference")
        if edit["op"] != "storyCard" or not isinstance(token, str) or token not in index.files:
            raise ValueError("原始参考已变化，请重新打开素材库")
        ident = "linked-" + token
        card = edit.get("card", {})
        if not isinstance(card, dict):
            raise ValueError("请核对要加入的参考卡")
        name = card.get("name")
        disabled = card.get("disabled", False)
        category = index.categories.get(token)
        if not category or ident in existing:
            raise ValueError("该参考已加入或无法关联，请刷新后核对")
        existing.add(ident)
        source = index.files[token]
        digest = fingerprint(source)
        key = _asset_id(digest)
        relative = f"assets/story/{digest}{source.suffix.lower()}"
        target = root / relative
        if target.resolve() != target or (key in assets and assets[key]["src"] != relative):
            raise ValueError("参考素材目录冲突")
        if key not in assets:
            asset = probe_import(source, "image", relative)
            assets[key] = asset.model_dump(exclude_none=True)
        edit["card"] = dict(id=ident, name=name or source.stem, kind=category, assetId=key, disabled=disabled)
        copies[target] = (source, digest)
    return {**doc, "assets": assets}, copies
