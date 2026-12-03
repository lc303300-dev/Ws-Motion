"""Check that delivered Alpha movies round-trip against the golden Skia frame."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("spec", type=Path)
    cli.add_argument("movies", type=Path, nargs="+")
    args = cli.parse_args()
    project = load_project(args.spec)
    w, h = project.meta.renderCanvas.width, project.meta.renderCanvas.height
    with Renderer(project, args.spec.resolve().parent) as renderer:
        expected = np.frombuffer(renderer.rgba(0, alpha=True), np.uint8).reshape(h, w, 4).astype(np.float32)
    report = {}
    with tempfile.TemporaryDirectory(dir=args.movies[0].resolve().parent) as directory:
        raw = Path(directory) / "frame.rgba"
        for movie in args.movies:
            decoder = ["-c:v", "libvpx-vp9"] if movie.suffix == ".webm" else []
            subprocess.run(["ffmpeg", "-y", "-v", "error", *decoder, "-i", str(movie), "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "rgba", str(raw)], check=True, capture_output=True,
                           encoding="utf-8", errors="replace")
            actual = np.frombuffer(raw.read_bytes(), np.uint8).reshape(h, w, 4).astype(np.float32)
            edges = (expected[:, :, 3] >= 32) & (expected[:, :, 3] <= 224)
            alpha = int(np.abs(actual[:, :, 3] - expected[:, :, 3]).max())
            composites = []
            for bg in (0, 255):
                premul = lambda image: (image[:, :, :3] - bg) * image[:, :, 3:] / 255 + bg
                difference = np.abs(premul(actual) - premul(expected))
                composites.append(round(float(np.percentile(difference[edges], 99)), 3))
            report[movie.name] = {"alphaErrorMax": alpha, "transparentPixel": actual[0, 0].tolist(),
                                  "compositeErrorP99": composites,
                                  "pass": bool(actual[0, 0, 3] == 0 and alpha <= 6 and max(composites) <= 8)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(row["pass"] for row in report.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
