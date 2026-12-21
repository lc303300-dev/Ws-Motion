"""Identify unchanged, verified Studio movies during this server session."""

import hashlib
from pathlib import Path

from motionforge.core.font_registry import FontRegistry
from motionforge.schema.project import resolve_asset


def movie_inputs(project, root, bitrate):
    """Include the export canvas override, all media and resolved font faces."""
    try:
        paths = {resolve_asset(root, asset.src) for asset in project.assets.values()}
        fonts = FontRegistry(project, root)
        faces = {}
        for comp in project.compositions.values():
            for layer in comp.layers:
                if layer.type != "text":
                    continue
                text = ("".join(row.text for row in layer.source_positions)
                        if layer.source_positions else layer.text)
                selected, _ = fonts.selection(layer.fontId, text, layer.preferFullFont)
                faces[layer.fontId, text, layer.preferFullFont] = selected
                paths.update(face.path for face in selected)
        spec = hashlib.sha256(project.model_dump_json(by_alias=True).encode("utf-8")).digest()
        return (spec, bitrate, faces), sorted(paths)
    except (OSError, ValueError, KeyError):
        # Unused assets or fonts may be missing. Let the renderer decide.
        return None


def fingerprints(paths, check_cancel):
    """Hash the files themselves, including replacements that preserve timestamps."""
    result = {}
    try:
        for path in paths:
            check_cancel()
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(4 * 1024**2):
                    digest.update(chunk)
                    check_cancel()
            result[path] = digest.digest()
        return result
    except OSError:
        return None


def movie_key(project, root: Path, bitrate, check_cancel):
    if project.adjustments or any(a.sourceKey or a.inputLut for a in project.assets.values()):
        return None
    inputs = movie_inputs(project, root, bitrate)
    if inputs is None:
        return None
    settings, paths = inputs
    files = fingerprints(paths, check_cancel)
    return (settings, files) if files is not None else None
