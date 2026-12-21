"""Run both enhancement paths on disposable fixtures. Fail on fallback."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace

import numpy as np

from motionforge.export import dlss5, neural
from motionforge.schema.project import Asset, Layer, NeuralSettings
from motionforge.studio.neural import RequestNR
from motionforge.studio import cut_live, neural_setup

ROOT = Path(__file__).resolve().parents[2]


def verify(work):
    plan = dlss5.settings(512, 288, True, strict=True)
    rng = np.random.default_rng(5)
    src = rng.integers(0, 256, (288, 512, 4), dtype=np.uint8)
    changed = []
    with dlss5.session(dict(plan, width=512, height=288, frames=3)) as frames:
        for i in range(3):
            pixels = np.roll(src, i, axis=1)
            out = np.frombuffer(frames.apply(pixels.tobytes()), np.uint8).reshape(src.shape)
            if not np.array_equal(pixels[..., 3], out[..., 3]) or not np.array_equal(
                    pixels[pixels[..., 3] == 0], out[pixels[..., 3] == 0]):
                raise RuntimeError("Alpha or hidden RGB changed")
            changed.append(int(np.count_nonzero(out != pixels)))
    if not all(changed):
        raise RuntimeError("Style 0 returned unmodified pixels")

    fx = SimpleNamespace(settings=NeuralSettings(), amount=1)
    try:
        for index in range(2):
            pixels = np.roll(src, index, axis=1)
            preview = cut_live.render(pixels, fx, "verify", index)
            if np.array_equal(preview[..., :3], pixels[..., :3]):
                raise RuntimeError("Studio preview returned unmodified RGB")
    finally:
        cut_live.close()

    stop = Event()
    assets = work / "assets"
    assets.mkdir()
    for command, scene, name, alpha in [
        ("cinema", "cinema_example.py", "cinema.mp4", False),
        ("render-3d", "three-ribbon.mjs", "three.mov", True),
    ]:
        result = assets / name
        subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", command,
                        str(ROOT / "scripts" / scene), "--dlss5", "--width", "512",
                        "--height", "288", "--fps", "12", "--duration", "0.5", "-o", str(result)],
                       cwd=ROOT, check=True, timeout=180)
        if neural.inspect(result, stop) != (512, 288, 12, 6, alpha):
            raise RuntimeError(f"Invalid {command} frames")

    asset = Asset(type="video", src="assets/cinema.mp4")
    layer = Layer(id="test", type="video", assetId="src")
    req = RequestNR(layer="test", revision=0, time=0, mode="full",
                    settings=NeuralSettings(passes=1, strength=1, tone=.15, structure=1, original=0))
    data, comparison = neural.process(work, "src", asset, layer, req, stop, print)
    if data["cached"] or data["frames"] != 6 or not comparison.is_file():
        raise RuntimeError("Expected a new six-frame VE result")
    return dict(style=plan["dlss5Status"], alpha=True, changedChannels=changed, previewFrames=2,
                cinemaFrames=6, threeFrames=6, veFrames=data["frames"],
                veSha256=neural.digest(neural.executable()))


if __name__ == "__main__":
    neural_setup.REPORT.unlink(missing_ok=True)
    missing, key = neural_setup.inventory()
    if missing:
        raise SystemExit("请先检查：" + "、".join(missing))
    cache = ROOT / "tasks/_cache"
    cache.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as tmp:
        os.environ.update(TEMP=tmp, TMP=tmp)
        report = verify(Path(tmp))
        if neural_setup.inventory() != ([], key):
            raise RuntimeError("运行环境已变化，请重新验收")
        report["fingerprint"] = key
        neural_setup.REPORT.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
