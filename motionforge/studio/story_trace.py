"""Resolve Studio movie checks to a specific editorial snapshot, never to the newest file."""
from collections import OrderedDict
from hashlib import sha256
import json
import os
from threading import Lock

from motionforge.io import file_digest, regular_file
from motionforge.versions import delivery_for, split_key, versions, version_key

MOVIE_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def capture(project, key, revision, fingerprint, path, inspection, check_cancel=lambda: None):
    """Record the project used by the worker, even if editing continued during its render."""
    selected = {s.layerId:s for s in project.story if s.layerId}
    timeline = inspection.get("timeline")
    start = timeline["start"] if timeline else 0
    end = timeline["end"] if timeline else project.meta.duration
    duration = end - start
    clips = []
    for layer in project.compositions["main"].layers:
        if path.suffix.lower() in (".mov", ".webm") and layer.excludeFromAlpha:
            continue
        if (layer.type not in ("video", "image", "precomp") or not layer.enabled
                or layer.start >= end or (layer.out or project.meta.duration) <= start):
            continue
        shot = selected.get(layer.id)
        take = None
        if shot and shot.selected:
            take = next((v for v in shot.takes if v.id==shot.selected and v.assetId==layer.assetId),None)
        clips.append(dict(id=layer.id, type=layer.type, assetId=layer.assetId, start=max(start, layer.start),
                          end=min(layer.out or end, end), mediaStart=layer.mediaStart,
                          layerStart=layer.start, reverseTrim=layer.reverseTrim,
                          playbackRate=layer.playbackRate, remapped=bool(layer.timeRemap), loop=layer.loop,
                          shot=shot.id if shot else None, takeId=take.id if take else None))
        if take and take.refs:
            # Preserve the input identities used at export, even after a card or pick changes.
            clips[-1]["refIds"] = [ref.assetId for ref in take.refs]
    tracks = [dict(id=t.id, assetId=t.assetId, group=t.group, start=max(start, t.start),
                   end=min(end,t.start+t.dur), mediaStart=t.mediaStart+max(0, start-t.start), gainDb=t.gainDb)
              for t in project.audio.tracks if t.enabled and t.start < end and t.start+t.dur > start]
    from .frame_comparison import picture_stamp
    return dict(schema=1, project=key, revision=revision, fingerprint=fingerprint,
                pictureSpec=picture_stamp(project),
                sha256=file_digest(path,check_cancel), bytes=path.stat().st_size, type=path.suffix.lower(),
                width=project.meta.renderCanvas.width, height=project.meta.renderCanvas.height,
                duration=duration, fps=project.meta.fps, frames=inspection.get("fullDecode",{}).get("frames"),
                clips=clips, tracks=tracks, **({"timeline": timeline} if timeline else {}))


def _read_report(file):
    """Accept only well-formed playback origins, never a path supplied by a sidecar."""
    try:
        record = json.loads(file.read_text(encoding="utf-8-sig"))
        source = record.get("storyOrigin")
        if not isinstance(source, dict) or source.get("schema") != 1:
            return None
        suffix = source.get("type")
        if suffix not in MOVIE_TYPES:
            return None
        if (not isinstance(source.get("tracks"), list) or not isinstance(source.get("clips"), list)
                or not all(isinstance(row, dict) for row in source["tracks"] + source["clips"])):
            return None
        if (not isinstance(source.get("project"), str) or not isinstance(source.get("sha256"), str)
                or not isinstance(source.get("duration"), (int, float))):
            return None
        name = file.name[:-len(".verify.json")] + suffix
        return name, (source, record.get("pass"))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def _files(folder, *, reports):
    """The parent directory is already canonical. Stat each visible file only once."""
    movies, checks = {}, {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith((".", "_")):
                    continue
                path = folder / entry.name
                video = path.suffix.lower() in MOVIE_TYPES
                if not video and not (reports and path.name.lower().endswith(".verify.json")):
                    continue
                try:
                    info = path.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not regular_file(info):
                    continue
                if video:
                    movies[path.name] = (path, info)
                elif info.st_size <= 4 * 1024**2:
                    report = _read_report(path)
                    if report:
                        checks[report[0]] = report[1]
    except OSError:
        pass
    return movies, checks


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


def _preview_id(owner, name, stat):
    # Separate a transient player URL from the stable lookup key and from content verification.
    return sha256(f"{owner}\n{name}\n{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ino}".encode()).hexdigest()[:32]


class PreviewFiles:
    """Reuse the listing for range requests. Validate membership and file identity on every hit."""

    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def remember(self, row, path):
        with self.lock:
            self.entries[row["preview"]] = row["owner"], path
            self.entries.move_to_end(row["preview"])
            while len(self.entries) > 2048:
                self.entries.popitem(last=False)

    def resolve(self, catalog, project, token):
        with self.lock:
            hit = self.entries.get(token)
        if hit:
            owner, path = hit
            base = split_key(project)[0]
            member, name = split_key(owner)
            if (base == "." or base not in catalog.roots or owner in catalog.trashed
                    or member not in catalog.groups[catalog.roots[base]]):
                return None
            spec = catalog.paths[member]
            if name:
                spec = spec.with_name(f"spec.v-{name}.json")
            try:
                if (delivery_for(spec) == path.parent and spec.is_file() and spec.resolve() == spec
                        and path.resolve() == path and path.is_file()
                        and token == _preview_id(owner, path.name, path.stat())):
                    return path
            except (OSError, RuntimeError):
                pass
            return None
        # A direct link or an evicted entry still works after a server restart.
        for owner, _, folder in _folders(catalog, project):
            movies, _ = _files(folder, reports=False)
            for path, info in movies.values():
                if token == _preview_id(owner, path.name, info):
                    self.remember({"preview": token, "owner": owner}, path)
                    return path
        return None


def catalog_entries(catalog, project):
    yield from _entries(_folders(catalog, project))


def version_entries(spec, project, key=None):
    """Only this version's reports. Hash a movie only when explicitly requested by key."""
    folder = delivery_for(spec)
    if folder.resolve() != folder:
        raise ValueError("交付目录不能使用链接")
    for row, path, source in _entries([(project, project, folder)]):
        if key and key not in (row["key"], row["name"]):
            continue
        if key:
            _verify(row, path, source)
        if source and source["project"] == project:
            yield row, source


def _entries(folders):
    for owner, branch, folder in folders:
        files, reports = _files(folder, reports=True)
        for filename in sorted(files.keys() | reports.keys()):
            path, stat = files.get(filename, (None, None))
            source, passed = reports.get(filename,(None,None))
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
                if isinstance(source.get("timeline"), dict):
                    row["timeline"] = source["timeline"]
                row.update(revision=source.get("revision"), fingerprint=source.get("fingerprint"),
                           duration=source["duration"], fps=source.get("fps"), frames=source.get("frames"),
                           width=source.get("width"), height=source.get("height"),
                           music=sum(t.get("group")=="BGM" for t in source["tracks"]),
                           effects=sum(t.get("group")=="SFX" for t in source["tracks"]))
            yield row, path, source


def _verify(row, path, source):
    if row["state"] == "recorded":
        try:
            matches = (file_digest(path) == source["sha256"]
                       and row["preview"] == _preview_id(row["owner"], path.name, path.stat()))
        except OSError:
            row["state"] = "missing"
        else:
            row["state"] = "verified" if matches else "changed"


def lookup(catalog, project, key="", detail=False, *, previews=None):
    items = []
    for row, path, source in catalog_entries(catalog,project):
        if key and key not in (row["key"],row["name"]):
            continue
        if previews is not None and path:
            previews.remember(row, path)
        if key and detail:
            _verify(row, path, source)
            if row["state"] == "verified":
                row["tracks"] = source["tracks"]
                row["clips"] = source["clips"]
        items.append(row)
    return sorted(items,key=lambda row:row["mtime"],reverse=True)
