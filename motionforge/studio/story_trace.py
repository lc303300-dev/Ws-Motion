"""Resolve Studio movie checks to a specific editorial snapshot, never to the newest file."""
from hashlib import sha256
import json
from pathlib import Path

from motionforge.versions import delivery_for, split_key, versions, version_key

MOVIE_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime"}


def file_digest(file, check_cancel=lambda: None):
    value = sha256()
    with file.open("rb") as stream:
        while chunk := stream.read(4 * 1024**2):
            check_cancel()
            value.update(chunk)
    return value.hexdigest()


def capture(project, key, revision, fingerprint, path, inspection, check_cancel=lambda: None):
    """Record the project used by the worker, even if editing continued during its render."""
    selected = {s.layerId:s for s in project.story if s.layerId}
    duration = project.meta.duration
    clips = []
    for layer in project.compositions["main"].layers:
        if layer.type not in ("video", "image", "precomp") or not layer.enabled or layer.start >= duration:
            continue
        shot = selected.get(layer.id)
        take = None
        if shot and shot.selected:
            take = next((v for v in shot.takes if v.id==shot.selected and v.assetId==layer.assetId),None)
        clips.append(dict(id=layer.id, type=layer.type, assetId=layer.assetId, start=layer.start,
                          end=min(layer.out or duration,duration), mediaStart=layer.mediaStart,
                          playbackRate=layer.playbackRate, remapped=bool(layer.timeRemap), loop=layer.loop,
                          shot=shot.id if shot else None, takeId=take.id if take else None))
    tracks = [dict(id=t.id, assetId=t.assetId, group=t.group, start=t.start,
                   end=min(duration,t.start+t.dur), mediaStart=t.mediaStart, gainDb=t.gainDb)
              for t in project.audio.tracks if t.enabled and t.start < duration]
    return dict(schema=1, project=key, revision=revision, fingerprint=fingerprint,
                sha256=file_digest(path,check_cancel), bytes=path.stat().st_size, type=path.suffix.lower(),
                width=project.meta.renderCanvas.width, height=project.meta.renderCanvas.height,
                duration=duration, fps=project.meta.fps, frames=inspection.get("fullDecode",{}).get("frames"),
                clips=clips, tracks=tracks)


def _reports(folder):
    for file in folder.glob("*.verify.json"):
        if not file.is_file() or file.resolve()!=file or file.stat().st_size>4*1024**2:
            continue
        try:
            record = json.loads(file.read_text(encoding="utf-8-sig"))
            source = record.get("storyOrigin")
            if not isinstance(source,dict) or source.get("schema")!=1:
                continue
            suffix = source.get("type")
            if suffix not in (".mp4",".mov"):
                continue
            if (not isinstance(source.get("tracks"),list) or not isinstance(source.get("clips"),list)
                    or not all(isinstance(row,dict) for row in source["tracks"]+source["clips"])):
                continue
            if (not isinstance(source.get("project"),str) or not isinstance(source.get("sha256"),str)
                    or not isinstance(source.get("duration"),(int,float))):
                continue
            name = file.name[:-len(".verify.json")]+suffix
            yield name, (source,record.get("pass"))
        except (OSError, ValueError, TypeError, AttributeError):
            continue


def _folders(catalog, project):
    base = split_key(project)[0]
    if base not in catalog.roots or base==".":
        return
    for member in catalog.groups[catalog.roots[base]]:
        for name, spec in versions(catalog.paths[member]):
            owner = version_key(member,name)
            folder = delivery_for(spec)
            if owner in catalog.trashed or not folder.is_dir() or folder.resolve()!=folder:
                continue
            yield owner, name or catalog.label(member), folder


def _movies(folder):
    for path in folder.iterdir():
        if (path.suffix.lower() in MOVIE_TYPES and not path.name.startswith((".", "_"))
                and path.is_file() and path.resolve() == path):
            yield path


def _preview_id(owner, name, stat):
    # Separate a transient player URL from the stable lookup key and from content verification.
    return sha256(f"{owner}\n{name}\n{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()[:32]


def preview_file(catalog, project, token):
    """Only a current entry from the active project family can be requested. No client paths."""
    for owner, _, folder in _folders(catalog, project):
        for path in _movies(folder):
            try:
                if token == _preview_id(owner, path.name, path.stat()):
                    return path
            except OSError:
                continue


def catalog_entries(catalog, project):
    for owner, branch, folder in _folders(catalog, project):
        reports = dict(_reports(folder))
        files = {p.name:p for p in _movies(folder)}
        for filename in sorted(files.keys() | reports.keys()):
            path = files.get(filename)
            source, passed = reports.get(filename,(None,None))
            try:
                stat = path.stat() if path else None
            except OSError:
                continue
            # A sidecar copied from a different branch is not proof of ownership.
            state = "missing" if not path else "unverified"
            if path and source:
                state = ("conflict" if owner!=source["project"] else
                         "changed" if source.get("bytes")!=stat.st_size else "recorded")
            key = sha256((owner+"\n"+filename).encode("utf-8")).hexdigest()[:24]
            row = dict(key=key, name=filename, owner=owner, branch=branch,
                       state=state, passed=passed, mtime=stat.st_mtime if stat else 0)
            if stat:
                row["preview"] = _preview_id(owner, filename, stat)
            if source and source["project"]==owner:
                row.update(revision=source.get("revision"), fingerprint=source.get("fingerprint"),
                           duration=source["duration"], fps=source.get("fps"), frames=source.get("frames"),
                           width=source.get("width"), height=source.get("height"),
                           music=sum(t.get("group")=="BGM" for t in source["tracks"]),
                           effects=sum(t.get("group")=="SFX" for t in source["tracks"]))
            yield row, path, source


def lookup(catalog, project, key="", detail=False):
    items = []
    for row, path, source in catalog_entries(catalog,project):
        if key and key not in (row["key"],row["name"]):
            continue
        if key and detail and row["state"]=="recorded":
            try:
                matches = (file_digest(path)==source["sha256"]
                           and row["preview"]==_preview_id(row["owner"], path.name, path.stat()))
            except OSError:
                row["state"]="missing"
            else:
                row["state"]="verified" if matches else "changed"
                if matches:
                    row["tracks"]=source["tracks"]
                    row["clips"]=source["clips"]
        items.append(row)
    return sorted(items,key=lambda row:row["mtime"],reverse=True)
