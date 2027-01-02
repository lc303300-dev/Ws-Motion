"""Compute local, version-scoped evidence on demand. Only identities leave this module."""
from pathlib import Path, PurePosixPath
import re

from motionforge.io import file_digest, regular_file
from . import native_log, story_trace
from .review import fingerprint


class Missing(ValueError):
    """Stable reason codes, never a local filename or provider exception."""


def _regular(path):
    try:
        if path.resolve() != path or not regular_file(path.lstat()):
            raise Missing("unsafeFile")
        st = path.stat()
        return st.st_size, st.st_mtime_ns, st.st_ino
    except (OSError, RuntimeError):
        raise Missing("fileMissing") from None


def _parts(name):
    if not isinstance(name, str) or not name or ":" in name or "\\" in name:
        raise ValueError("请用工程内相对路径")
    rel = PurePosixPath(name)
    if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != name:
        raise ValueError("路径不能越过工程边界")
    return rel.parts


def _check_locator(name):
    parts = _parts(name)
    if (not 2 <= len(parts) <= 8 or parts[0] != "02-work" or parts[1] in ("workbench", "review")
            or any(p.startswith(".") for p in parts)
            or Path(parts[-1]).suffix.lower() not in (".json", ".jsonl", ".txt", ".srt", ".vtt", ".csv", ".md")):
        raise ValueError("请指定 02-work 中已有的文本检查结果")
    # Resolve one component at a time after a task moves, without storing plaintext paths.
    return [fingerprint(part) for part in parts[1:]]


class Evidence:
    def __init__(self, spec, project, doc):
        self.spec, self.project, self.doc = spec, project, doc
        self.version = fingerprint(doc)
        self.files, self.folders, self.targets = {}, {}, {}
        self.shots = {s["id"]: s for s in doc.get("story", ())}
        self.rows = native_log.by_key(doc)

    def _content(self, path):
        if path not in self.files:
            before = _regular(path)
            try:
                value = file_digest(path)
            except OSError:
                raise Missing("fileMissing") from None
            if _regular(path) != before:
                raise Missing("fileChangedDuringRead")
            self.files[path] = (before, value)
        return self.files[path][1]

    def unchanged(self):
        if any(_regular(path) != st for path, (st, _) in self.files.items()):
            raise Missing("fileChangedDuringRead")

    def _source(self, name):
        try:
            path = self.spec.parent.joinpath(*_parts(name.replace("\\", "/")))
        except (ValueError, AttributeError):
            raise Missing("unsafeFile") from None
        value = self._content(path)
        if not self.files[path][0][0]:
            raise Missing("emptySource")
        return value

    def _asset(self, key):
        asset = self.doc.get("assets", {}).get(key)
        if not asset:
            raise Missing("assetMissing")
        return {k: self._source(v) if v and k in ("src", "inputLut", "cameraSync") else v
                for k, v in asset.items()}

    def _dependencies(self, item, comp, seen):
        """Follow bound inputs only, including nested compositions, fonts and parents."""
        identity = comp, item["id"]
        if identity in seen:
            return []
        seen.add(identity)
        result = [item]
        for asset in (item.get("assetId"), (item.get("sourceInk") or {}).get("assetId")):
            if asset:
                result.append(self.target("asset:" + asset))
        if item.get("fontId"):
            font = self.doc.get("fonts", {}).get(item["fontId"])
            if not font:
                raise Missing("fontMissing")
            result.append({k: self._source(v) if v and k in ("file", "subsetFile") else v
                           for k, v in font.items()})
        for source in (item.get("lut"), (item.get("grade") or {}).get("inputLut")):
            if source:
                result.append(self._source(source))
        if parent := item.get("parent"):
            row = next((r for r in self.doc["compositions"][comp]["layers"] if r["id"] == parent), None)
            if row is None:
                raise Missing("parentMissing")
            result.extend(self._dependencies(row, comp, seen))
        if nested := item.get("compId"):
            composition = self.doc["compositions"].get(nested)
            if not composition:
                raise Missing("compositionMissing")
            result.append({k: v for k, v in composition.items() if k != "layers"})
            for layer in composition["layers"]:
                result.extend(self._dependencies(layer, nested, seen))
        return result

    def target(self, key):
        if key in self.targets:
            return self.targets[key]
        kind, _, ident = key.partition(":")
        if key == "duration":
            data = [self.doc["meta"][k] for k in ("fps", "duration")]
        elif key == "project":
            data = [self.version, [self.target("asset:" + k) for k in sorted(self.doc.get("assets", {}))],
                    [self.target(k) for k in self.rows]]
        elif kind == "asset":
            data = self._asset(ident)
        elif kind == "shot":
            shot = self.shots.get(ident)
            if not shot:
                raise Missing("shotMissing")
            assets = {v["assetId"] for t in shot.get("takes", ()) for v in (t, *t.get("refs", ()))
                      if v.get("assetId")}
            data = [shot, [self.target("asset:" + k) for k in sorted(assets)]]
        elif key in self.rows:
            row = self.rows[key]
            data = [self.doc["meta"].get("renderCanvas"), self.doc["meta"]["fps"], row["start"], row["end"],
                    self._dependencies(row["item"], "main", set())]
        else:
            raise Missing("targetMissing")
        self.targets[key] = fingerprint([key, data])
        return self.targets[key]

    def _locate(self, locator):
        path = self.spec.parent.parent / "02-work"
        for part in locator:
            if path not in self.folders:
                if path.resolve() != path or not path.is_dir():
                    raise Missing("fileMissing")
                self.folders[path] = {fingerprint(p.name): p for p in path.iterdir()}
            path = self.folders[path].get(part)
            if path is None:
                raise Missing("fileMissing")
        return path

    def evidence(self, evidence, *, saved=False, targets=()):
        """Check only what the source proves. A matching local file is not a quality judgment."""
        if not isinstance(evidence, dict) or len(evidence) != 1:
            raise ValueError("evidence 只能指定一个 file、receipt 或 delivery")
        kind, key = next(iter(evidence.items()))
        if kind == "file":
            locator = key if saved else _check_locator(key)
            try:
                path = self._locate(locator)
                stamp = self._content(path)
            except (OSError, RuntimeError):
                raise Missing("fileMissing") from None
            return dict(evidence=dict(file=locator), proof=stamp,
                        basis="fileBytes" if self.files[path][0][0] else "emptyFile")
        if kind == "receipt":
            native_log.identify(key)
            event = native_log.lookup(self.spec, key)
            if not event or event["kind"] != "edit" or event["state"] != "verified":
                raise Missing("unverifiedReceipt")
            if not saved and event["after"] != self.version:
                raise Missing("receiptVersionChanged")
            touched = set(event.get("changes", {}))
            touched.update("shot:" + r["shot"] for r in event.get("storyDrafts", ()) if "shot" in r)
            if "meta" in event.get("sections", ()):
                touched.add("duration")
            if set(targets) - touched - {"project"}:
                raise Missing("receiptTargetMismatch")
            return dict(evidence=evidence, proof=fingerprint(event), basis="editReceipt")
        if kind == "delivery":
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{24}", key):
                raise ValueError("delivery 需要本版交付编号")
            rows = list(story_trace.version_entries(self.spec, self.project, key))
            if len(rows) != 1:
                raise Missing("deliveryMissing")
            row, origin = rows[0]
            if row["state"] != "verified" or row.get("passed") is not True:
                raise Missing("unverifiedDelivery")
            if origin.get("fingerprint") != self.version:
                raise Missing("deliveryVersionChanged")
            return dict(evidence=evidence, proof=fingerprint(origin), basis="deliveryCheck")
        raise ValueError("请指定已有检查文件、原生写入回执或交付编号")
