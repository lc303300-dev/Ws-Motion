"""Portable, bounded evidence for explicitly checked source transcripts."""
from hashlib import sha256
from pathlib import Path

from motionforge.io import file_version, regular_file
from motionforge.schema.cue_links import CueMediaCheck, asset_stamp
from motionforge.schema.project import Asset


_LIMIT = 1024 * 1024
_BLOCK = 64 * 1024
_SAMPLES = 15  # Includes the exact beginning, middle and end.


def media_check(path: Path):
    """Hash all bytes of small files, or fifteen evenly spaced windows of a large file."""
    try:
        before = path.lstat()
        size = before.st_size
        if not regular_file(before) or not size:
            raise ValueError("源字幕需要可读的普通素材文件")
        full = size <= _LIMIT
        step = size if full else _BLOCK
        digest = sha256()
        with path.open("rb", buffering=0) as stream:
            for i in range(1 if full else _SAMPLES):
                stream.seek((size - step) * i // (_SAMPLES - 1))
                block = stream.read(step)
                if len(block) != step:
                    raise ValueError("素材在读取期间发生变化，请重新核对")
                digest.update(block)
        if file_version(before) != file_version(path.lstat()):
            raise ValueError("素材在读取期间发生变化，请重新核对")
    except OSError as exc:
        raise ValueError("无法读取字幕原片，请检查素材是否在线") from exc
    return CueMediaCheck(method="full" if full else "sample-v1", size=size, sha256=digest.hexdigest())


def original_check(root, asset):
    from motionforge.core.cut_color import original
    if root is None:
        raise ValueError("核对源字幕内容需要工程目录")
    try:
        return media_check(original(Path(root), asset))
    except OSError as exc:
        raise ValueError("无法读取字幕原片，请检查素材是否在线") from exc


def matched(expected, actual):
    if expected != actual:
        raise ValueError("源字幕与当前原片内容不一致，请核实素材和版本，保留原话")
    return dict(status="matched", method=actual.method,
                bytesRead=actual.size if actual.method == "full" else _SAMPLES * _BLOCK)


def relink_cues(doc, mapping, verified, cache):
    """Called only for bundle originals already checked against manifest size and hash."""
    for row in doc.get("cueSources", {}).values():
        old = Asset.model_validate(doc["assets"][row["assetId"]])
        key = old.sourceKey
        if not key or key not in mapping:
            continue
        if not verified or key not in verified or row["assetStamp"] != asset_stamp(old):
            raise ValueError("源字幕原有素材版本已失效或重连未核实，请先核对原片")
        if row.get("mediaCheck"):
            if key not in cache:
                cache[key] = media_check(verified[key])
            matched(CueMediaCheck.model_validate(row["mediaCheck"]), cache[key])
        row["assetStamp"] = asset_stamp(old.model_copy(update={"sourceKey": mapping[key]}))
