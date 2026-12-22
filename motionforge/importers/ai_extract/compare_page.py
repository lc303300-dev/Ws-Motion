"""Compare native Skia page pixels and ink with an Illustrator reference."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from motionforge.export.ffmpeg_pipe import frame_count
from motionforge.importers.ink_verify import drift
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project, read_spec


def provenance(page_dir):
    root = Path(page_dir)
    metadata = root / "source.json"
    if metadata.is_file():
        value = read_spec(metadata)
        return (root / value["reference"], root / value["background"], value["inkBoxes"], value["page"])
    value = read_spec(root / "blocks.json")
    return (root / "full.png", root / "assets/bg.png", [b["ink"] for b in value["blocks"] if b.get("ink")], value["page"])


def render_page(page_dir, out_png, width=None, height=None, scale=1, *, spec=None):
    path = Path(spec) if spec else Path(page_dir) / "spec.json"
    project = load_project(path)
    size = project.meta.renderCanvas
    if width is not None or height is not None:
        resized = size.model_copy(update={"width": width or size.width, "height": height or size.height})
        project = project.model_copy(update={"meta": project.meta.model_copy(update={"renderCanvas": resized})})
    end = (frame_count(project.meta.duration, project.meta.fps) - 1) / project.meta.fps
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)
    with Renderer(project, path.resolve().parent) as renderer:
        surface, _ = renderer.render(end, scale=scale)
        surface.makeImageSnapshot().save(str(out_png))
    return out_png


def pixels(reference, rendered):
    with Image.open(reference) as original, Image.open(rendered) as output:
        reference_rgb = original.convert("RGB")
        render_rgb = output.convert("RGB")
        if render_rgb.size != reference_rgb.size:
            render_rgb = render_rgb.resize(reference_rgb.size, Image.Resampling.LANCZOS)
        a, b = np.asarray(reference_rgb), np.asarray(render_rgb)
    return a, b, np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)


def compare(page_dir, shot_png, *, design_width=None):
    reference, background, boxes, page = provenance(page_dir)
    a, b, delta = pixels(reference, shot_png)
    if design_width is None:
        spec = Path(page_dir) / "spec.json"
        design_width = load_project(spec).compositions["main"].width if spec.is_file() else 1920
    factor = delta.shape[1] / design_width
    mask = np.zeros(delta.shape, dtype=bool)
    blocks = []
    for index, box in enumerate(boxes):
        l, t, r, g = (int(value * factor) for value in box)
        local = delta[max(0, t):g + 1, max(0, l):r + 1]
        if local.size:
            mask[max(0, t):g + 1, max(0, l):r + 1] = True
            blocks.append({"index": index, "meanDiff": round(float(local.mean()), 3),
                           "px_gt_30": int((local > 30).sum())})
    coverage = {}
    if background.is_file():
        with Image.open(background) as image:
            bg = np.asarray(image.convert("RGB").resize((delta.shape[1], delta.shape[0]), Image.Resampling.LANCZOS))
        coverage = drift(a, b, bg, boxes, factor)
    return {"page": page, "shot": str(shot_png), "whole_meanDiff": round(float(delta.mean()), 3),
            "text_meanDiff": round(float(delta[mask].mean()), 3) if mask.any() else 0.0,
            "bg_meanDiff": round(float(delta[~mask].mean()), 3) if (~mask).any() else 0.0,
            "text_px_gt_30": int((delta[mask] > 30).sum()), "bg_px_gt_30": int((delta[~mask] > 30).sum()),
            "blocks": blocks, **coverage}


def save_diff_vis(page_dir, shot_png, out_png, gain=4):
    reference, _, _, _ = provenance(page_dir)
    _, _, delta = pixels(reference, shot_png)
    Image.fromarray(np.clip(delta * gain, 0, 255).astype(np.uint8)).save(out_png)
    return out_png


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("page_dir", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--diff", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--scale", type=float, default=1)
    args = parser.parse_args(argv)
    shot = args.out or args.page_dir / "_render.png"
    render_page(args.page_dir, shot, scale=args.scale, spec=args.project)
    result = compare(args.page_dir, shot)
    if args.diff:
        result["diffVis"] = str(save_diff_vis(args.page_dir, shot, args.diff))
    if args.json:
        atomic_json(args.json, result)
    import os
    if os.environ.get("MOTIONFORGE_PRETTY") == "1":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return int(result["whole_meanDiff"] > 8 or not result.get("pass", True))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
