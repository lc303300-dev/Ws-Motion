"""Resolve project subsets, installed faces and deterministic fallback chains."""

import hashlib
import json
import os
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import skia
from fontTools.ttLib import TTCollection, TTFont
from fontTools.varLib.instancer import instantiateVariableFont

from motionforge.schema.project import FontSpec, Project, resolve_asset


WEIGHT_AXIS = int.from_bytes(b"wght", "big")
ROOT = Path(__file__).resolve().parents[2]
WINDOWS_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
FONT_SUFFIXES = {".ttf", ".otf", ".ttc", ".otc"}
MACOS_FONT_DIRS = (
    Path.home() / "Library/Fonts",
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts"),
)
LINUX_FONT_DIRS = (
    Path.home() / ".local/share/fonts",
    Path("/usr/local/share/fonts"),
    Path("/usr/share/fonts"),
)


@dataclass(frozen=True, slots=True)
class Face:
    path: Path
    index: int = 0
    ae_name: str | None = None


@lru_cache(maxsize=64)
def font_info(face: Face):
    with TTFont(face.path, fontNumber=face.index, lazy=True) as font:
        weight = next((axis for axis in font["fvar"].axes if axis.axisTag == "wght"), None) if "fvar" in font else None
        limits = (weight.minValue, weight.maxValue) if weight else None
        return frozenset((font.getBestCmap() or {}).keys()), font["name"].getDebugName(6), limits


@lru_cache(maxsize=64)
def font_bytes(face: Face) -> bytes:
    return face.path.read_bytes()


def is_drawable(char):
    return not char.isspace() and unicodedata.category(char) != "Cf" and not (
        0xFE00 <= ord(char) <= 0xFE0F or 0xE0100 <= ord(char) <= 0xE01EF)


def _discover_font_files() -> list[Path]:
    if os.name == "nt":
        import winreg

        directories = set()
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as registry:
            count = winreg.QueryInfoKey(registry)[1]
            for position in range(count):
                _, filename, _ = winreg.EnumValue(registry, position)
                if isinstance(filename, str):
                    path = WINDOWS_FONTS / filename
                    if path.suffix.lower() in FONT_SUFFIXES and path.is_file():
                        directories.add(path)
        return sorted(directories)

    roots = MACOS_FONT_DIRS if sys.platform == "darwin" else LINUX_FONT_DIRS
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            candidates = sorted(root.rglob("*"))
        except OSError:
            continue
        for path in candidates:
            if path.is_file() and path.suffix.lower() in FONT_SUFFIXES and path not in seen:
                seen.add(path)
                found.append(path)
    return found


@lru_cache(maxsize=1)
def installed_fonts() -> dict[str, Face]:
    """Index system-installed font faces by family and PostScript name."""
    result, base_families = {}, {}
    for path in _discover_font_files():
        try:
            if path.suffix.lower() in {".ttc", ".otc"}:
                collection = TTCollection(path, lazy=True)
                fonts = collection.fonts
            else:
                fonts = [TTFont(path, lazy=True)]
            try:
                for index, font in enumerate(fonts):
                    names = font["name"]
                    ae_name = names.getDebugName(6)
                    face = Face(path, index, ae_name)
                    for name in (ae_name, names.getDebugName(4)):
                        if name:
                            result.setdefault(name.casefold(), face)
                    for name in (names.getDebugName(1), names.getDebugName(16)):
                        if name:
                            regular = (names.getDebugName(2) or "").casefold() in {"regular", "normal", "book"}
                            if regular or name.casefold() not in base_families:
                                base_families[name.casefold()] = face
            finally:
                for font in fonts:
                    font.close()
        except (OSError, KeyError, ValueError):
            continue
    return {**base_families, **result}


@lru_cache(maxsize=128)
def skia_face(face: Face, weight: float | None):
    original = skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(font_bytes(face)), face.index)
    if original is None:
        raise ValueError(f"could not load font: {face.path}")
    limits = font_info(face)[2]
    if weight is None or limits is None:
        return original, face, None
    weight = min(limits[1], max(limits[0], weight))
    try:
        variation = skia.FontArguments.VariationPosition
        coordinates = variation.Coordinates([variation.Coordinate(WEIGHT_AXIS, weight)])
        position = variation(coordinates)
        args = skia.FontArguments().setVariationDesignPosition(position)
        clone = original.makeClone(args)
        if clone is not None and any(c.axis == WEIGHT_AXIS and abs(c.value - weight) < 0.001
                                     for c in clone.getVariationDesignPosition()):
            return clone, face, weight
    except (AttributeError, RuntimeError, TypeError):
        pass
    directory = ROOT / "tasks/_cache/fonts"
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(font_bytes(face)).hexdigest()
    path = directory / f"{digest}-{face.index}-{weight:g}{face.path.suffix if face.path.suffix == '.otf' else '.ttf'}"
    if not path.exists():
        with TTFont(face.path, fontNumber=face.index) as font:
            instance = instantiateVariableFont(font, {"wght": weight}, inplace=True)
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as temporary:
                try:
                    instance.save(temporary)
                except BaseException:
                    temporary.close()
                    Path(temporary.name).unlink(missing_ok=True)
                    raise
            try:
                os.replace(temporary.name, path)
            finally:
                Path(temporary.name).unlink(missing_ok=True)
    static = Face(path, ae_name=face.ae_name)
    return skia_face(static, None)


class FontRegistry:
    def __init__(self, project: Project, root: Path):
        self.project = project
        self.root = root
        directory = ROOT / "fonts"
        path = directory / "registry.json"
        entries = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        self.entries = {name.casefold(): entry for name, entry in entries.items()}
        self.directory = directory
        self.selections = {}
        self.font_sources = {}

    def lookup(self, name: str) -> Face | None:
        entry = self.entries.get(name.casefold())
        if entry:
            path = (WINDOWS_FONTS / entry["systemFile"] if "systemFile" in entry else self.directory / entry["file"])
            if path.is_file():
                return Face(path, entry.get("faceIndex", 0), entry.get("aePostScriptName"))
            if entry.get("aePostScriptName"):
                found = installed_fonts().get(entry["aePostScriptName"].casefold())
                if found is not None:
                    return found
        return installed_fonts().get(name.casefold())

    def full_face(self, entry: FontSpec) -> Face | None:
        if entry.file:
            return Face(resolve_asset(self.root, entry.file), entry.faceIndex, entry.aePostScriptName)
        primary = self.lookup(entry.aePostScriptName or entry.family)
        return primary or self.lookup(entry.family)

    def _sources(self, font_id):
        # Resolve paths once per font in this project snapshot, not once per subtitle.
        if font_id in self.font_sources:
            return self.font_sources[font_id]
        entry = self.project.fonts[font_id]
        full = self.full_face(entry)
        subset = Face(resolve_asset(self.root, entry.subsetFile), 0) if entry.subsetFile else None
        fallback_names = (
            ("Noto Sans SC", "PingFang SC", "Hiragino Sans GB", "Songti SC", "STHeiti", "Arial Unicode MS", "Arial", "Helvetica")
            if sys.platform == "darwin"
            else ("Noto Sans SC", "Microsoft YaHei", "SimSun", "Arial")
        )
        fallbacks = tuple(self.lookup(name) for name in (*entry.fallbacks, *fallback_names))
        self.font_sources[font_id] = full, subset, fallbacks
        return self.font_sources[font_id]

    def selection(self, font_id: str, text: str, prefer_full: bool = False):
        key = font_id, text, prefer_full
        if key in self.selections:
            return self.selections[key]
        wanted = {ord(char) for char in text if is_drawable(char)}
        full, subset, fallbacks = self._sources(font_id)
        subset_missing = wanted - font_info(subset)[0] if subset else set()
        use_full = bool(full and (prefer_full or subset_missing or subset is None))
        first = full if use_full else subset
        faces = list(dict.fromkeys(candidate for candidate in (first, *fallbacks) if candidate))
        if not faces:
            raise ValueError(f"fonts.{font_id}: no usable local font for {entry.family}")
        covered = set()
        for face in faces:
            covered.update(wanted & font_info(face)[0])
        primary_missing = wanted - font_info(faces[0])[0]
        chars = lambda codes: "".join(chr(code) for code in sorted(codes))
        result = tuple(faces), {"fontId": font_id, "subsetMissing": chars(subset_missing),
                                "switchedToFull": bool(subset and use_full), "fallback": chars(primary_missing & covered),
                                "missing": chars(wanted - covered), "hasFullFont": full is not None}
        self.selections[key] = result
        return result

    def check_coverage(self, font_id: str, text: str, prefer_full: bool = False):
        return self.selection(font_id, text, prefer_full)[1]

    def warnings(self):
        items = []
        for cid, comp in self.project.compositions.items():
            for layer in comp.layers:
                if layer.type != "text":
                    continue
                positioned = layer.source_positions
                text = "".join(row.text for row in positioned) if positioned else layer.text
                status = self.check_coverage(layer.fontId, text, layer.preferFullFont)
                if status["subsetMissing"] or status["missing"] or status["fallback"]:
                    items.append({"composition": cid, "layerId": layer.id, **status})
        return items
