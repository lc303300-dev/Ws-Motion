"""File-only interchange. Deliberately independent of authoring tools and cloud generation."""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import tempfile

import av

from motionforge.studio.media_import import probe_import
from motionforge.studio.state import ProjectStore


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def receive(package: Path, spec: Path, *, with_cues=False):
    root = package.resolve(strict=True)
    index = root / "manifest.json"
    if not index.resolve().is_relative_to(root):
        raise ValueError("Manifest outside package")
    m = json.loads(index.read_text(encoding="utf-8"))
    if not isinstance(m, dict) or m.get("version") != 1 or not isinstance(m.get("files"), list):
        raise ValueError("Unsupported manifest")
    rate, count = m.get("sample_rate"), m.get("duration_samples")
    if rate != 48000 or type(count) is not int or count <= 0:
        raise ValueError("Expected positive duration and 48 kHz")
    for row in m["files"]:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise ValueError("Malformed file entry")
        rel = PureWindowsPath(row["path"])
        if rel.anchor or ".." in rel.parts or ":" in row["path"] or not (root/row["path"]).resolve().is_relative_to(root):
            raise ValueError("Path outside package")

    def selected(role):
        matches = [item for item in m["files"] if item.get("role") == role]
        if len(matches) != 1:
            raise ValueError(f"Expected one {role}")
        src = root / matches[0]["path"]
        key = digest(src)
        if key != matches[0].get("sha256"):
            raise ValueError(f"Checksum mismatch for {role}")
        return src, key

    src, key = selected("master")
    result = {"sha256": key, "duration": count/rate}
    if with_cues:
        cue_file, checksum = selected("cues")
        data = cue_file.read_bytes()
        if hashlib.sha256(data).hexdigest() != checksum:
            raise ValueError("Cues changed during import")
        cues = json.loads(data.decode("utf-8"))
        if not isinstance(cues, list) or any(not isinstance(c, dict) or type(c.get("sample")) is not int
                                            or not 0 <= c["sample"] < count for c in cues):
            raise ValueError("Invalid cue positions")
        result.update(cues=cues, sample_rate=rate)
    store = ProjectStore(spec)
    project = store.path.parent
    directory = project / "assets" / "score"
    if not directory.resolve().is_relative_to(project):
        raise ValueError("Destination outside project")
    dest = directory / (key + ".wav")
    asset_id = "score-" + key
    tracks = list(store.document.get("audio", {}).get("tracks", []))
    slot = "score-bgm"
    old = next((t for t in tracks if t["id"] == slot), None)
    if old and (old["group"] != "BGM" or not old["assetId"].startswith("score-")):
        raise ValueError("Track name conflict")
    if any(t["group"] == "BGM" and t is not old and t.get("enabled", True) for t in tracks):
        raise ValueError("Another BGM is enabled. Mute it before importing a master.")
    duration = count/rate
    if duration > store.project.meta.duration + 1e-7:
        raise ValueError("Master longer than timeline")
    track = dict(id=slot, group="BGM", assetId=asset_id, start=0, dur=duration, mediaStart=0,
                 gainDb=0, fadeIn=0, fadeOut=0, enabled=True, comment="Local score")
    if old:
        tracks[tracks.index(old)] = old if old["assetId"] == asset_id else track
    else:
        tracks.append(track)
    with tempfile.TemporaryDirectory(dir=project) as tmp:
        pending = Path(tmp)/"mix.wav"
        shutil.copyfile(src, pending)
        if digest(pending) != key:
            raise ValueError("Source changed during import")
        asset = probe_import(pending, "audio", dest.relative_to(project).as_posix())
        with av.open(str(pending)) as container:
            stream = container.streams.audio[0]
            if (container.format.name != "wav" or len(container.streams) != 1 or stream.codec_context.name != "pcm_s24le"
                    or stream.rate != rate or stream.channels != 2 or sum(f.samples for f in container.decode(stream)) != count):
                raise ValueError("Invalid or incomplete stereo PCM24 master")
        assets = dict(store.document.get("assets", {}))
        value = asset.model_dump(exclude_none=True)
        if asset_id in assets and assets[asset_id] != value:
            raise ValueError("Asset ID conflict")
        assets[asset_id] = value
        if old and not any(t["assetId"] == old["assetId"] for t in tracks):
            assets.pop(old["assetId"])
        ops = [dict(op="add", path="/assets", value=assets),
               dict(op="add", path="/audio", value={"tracks": tracks})]
        store.temporary(ops, revision=0)
        directory.mkdir(parents=True, exist_ok=True)
        created = False
        try:
            try:
                os.link(pending, dest)
                created = True
            except FileExistsError:
                if dest.is_symlink() or digest(dest) != key:
                    raise ValueError("Destination conflict")
            store.edit(ops, revision=0)
        except Exception:
            if created:
                dest.unlink(missing_ok=True)
            raise
    return dict(result, track=slot, asset=asset.src, changed=bool(store.revision))
