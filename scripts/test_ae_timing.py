"""Optional AE end-to-end mixed-rate, stretch, nested time remap and PCM tests."""

import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import av
import numpy as np

from motionforge.ae.direct import export_direct
from motionforge.ae.runner import engine_lock, resolve_ae
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project
from scripts.clock_cards import clock_cards


def _short_cuts(video, fps):
    """One frame of black between clips of increasing length on each clock."""
    rates = (1.25, 1.2, 1.4, 1.1, .8, .75, .70, .9, 1.3, 1.6, 1.7, 2, 1.5, .5, 2.5, .4)
    limit = round(fps * 2) - 1
    for i, rate in enumerate(rates):
        start, length = i % 2, 1
        while start < limit:
            end = min(start + length, limit)
            yield dict(video, id=f"speed{i}-{length}", playbackRate=rate,
                       transform=dict(x=(i % 4) * video["width"], y=(i // 4) * video["height"]),
                       **{"in": start / fps, "out": end / fps})
            start, length = end + 1, length + 1


def timing_fixture(root, fps, source_fps, *, compact=False, phase=0):
    """Sixteen independent clocks. Stripe values encode the frame index plus one."""
    w, h = 160, 96
    clock_cards(root / "clock.mp4", round(source_fps * 2) + bool(phase), fps=source_fps, phase=phase)
    ticks = np.zeros((3 * 48000, 2), dtype="<i2")
    for i in range(22):
        if i != 2:
            ticks[4800 * i:4800 * i + 240, 0] = 12000
    with wave.open(str(root / "ticks.wav"), "wb") as audio:
        audio.setparams((2, 2, 48000, 0, "NONE", ""))
        audio.writeframes(ticks.tobytes())

    video = dict(type="video", assetId="v", width=w, height=h, fit="stretch")
    comp = dict(type="precomp", compId="nested")
    keys = dict(k=[dict(t=0, v=0), dict(t=.75, v=1.2), dict(t=1, v=.2), dict(t=2, v=1.2)])
    variants = [
        ("normal", video), ("faster", dict(video, playbackRate=1.2)), ("half", dict(video, playbackRate=.5)),
        ("trim", dict(video, mediaStart=.075, **{"in": .1, "out": 1.88})),
        ("reverse", dict(video, playbackRate=-1)), ("back", dict(video, playbackRate=-.5, mediaStart=1.5)),
        ("freeze", dict(video, playbackRate=0, mediaStart=.8)), ("loop", dict(video, loop=True, mediaStart=1.72)),
        ("stretch", dict(video, playbackRate=1.5, **{"in": .1, "out": .83})),
        ("ramp", dict(video, timeRemap=keys)), ("pre", comp), ("slowComp", dict(comp, playbackRate=.5)),
        ("loopComp", dict(comp, playbackRate=1.5, loop=True, mediaStart=.5)),
        ("revComp", dict(comp, playbackRate=-1)), ("remapComp", dict(comp, timeRemap=keys)),
        ("trimComp", dict(comp, mediaStart=.2, **{"in": .13})),
    ]
    duration = round(fps * 2) / fps
    if compact:
        layers = list(_short_cuts(video, fps))
    else:
        layers = [dict(layer, id=name, transform=dict(x=(i % 4) * w, y=(i // 4) * h))
                  for i, (name, layer) in enumerate(variants)]
    size = dict(width=w * 4, height=h * 4)
    return Project.model_validate(dict(
        schemaVersion="1.0",
        meta=dict(title="MixedClock", fps=fps, duration=duration, renderCanvas=size, designCanvas=size),
        compositions=dict(main=dict(**size, duration=duration, layers=layers),
                          nested=dict(width=w, height=h, duration=duration, layers=[dict(video, id="plate")])),
        assets=dict(v=dict(type="video", src="clock.mp4"), a=dict(type="audio", src="ticks.wav")),
        audio=dict(tracks=[dict(id="trim", group="SFX", assetId="a", start=.25, mediaStart=.2, dur=1.5,
                                fadeIn=.5, fadeOut=.3, gainDb=-6)])))


def stripes(pixels):
    bits = pixels[46::96, 10::20, 0].reshape(16, 8) > 100
    return bits @ (1 << np.arange(8))


@unittest.skipUnless(sys.platform == "win32", "Windows After Effects required")
class AETiming(unittest.TestCase):
    def compare(self, root, fps, source_fps, *, compact=False, phase=0):
        try:
            _, renderer = resolve_ae()
        except FileNotFoundError:
            self.skipTest("After Effects unavailable")
        if not renderer:
            self.skipTest("aerender unavailable")
        project = timing_fixture(root, fps, source_fps, compact=compact, phase=phase)
        result = export_direct(project, root, progress=lambda *_: None)
        self.assertFalse(result["bakedLayers"])
        count = round(fps * 2)
        with Renderer(project, root) as reference:
            expected = [stripes(np.asarray(reference.render(i / fps)[0].makeImageSnapshot())) for i in range(count)]
        if phase:
            self.assertEqual(len(result["alignedSources"]), 1)
            np.testing.assert_array_equal(np.array(expected)[:, 0], np.arange(1, count + 1))
            np.testing.assert_array_equal(np.array(expected)[:, 4], np.arange(count + 1, 1, -1))
        template = os.environ.get("MOTIONFORGE_AE_LOSSLESS", "无损")
        with engine_lock():
            proc = subprocess.run([str(renderer), "-project", result["aep"], "-comp", project.meta.title,
                                   "-s", "0", "-e", str(count - 1), "-OMtemplate", template,
                                   "-output", str(root / "check.avi")],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240,
                                  encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stdout[-1200:])
        movie, = [file for file in root.glob("check.*") if file.stat().st_size]
        with av.open(str(movie)) as media:
            frames = [stripes(frame.to_ndarray(format="rgb24")) for frame in media.decode(video=0)]
        np.testing.assert_array_equal(frames, expected)
        with av.open(str(movie)) as media:
            audio = media.streams.audio[0]
            self.assertEqual((audio.name, audio.rate, audio.channels), ("pcm_s16le", 48000, 2))
            decoded = np.concatenate([frame.to_ndarray().reshape(-1, 2) for frame in media.decode(audio=0)])
        self.assertEqual(len(decoded), round(count / fps * 48000))
        hits = np.flatnonzero(decoded[:, 0] > 500)
        starts = hits[np.r_[True, np.diff(hits) > 1200]]
        np.testing.assert_allclose(starts, np.arange(14) * 4800 + 16800, atol=2, rtol=0)
        # +0.25 s timeline delay, 0.2 s source trim, -6 dB gain, fades on both sides.
        peaks = [decoded[i:i + 220, 0].max() for i in starts]
        self.assertAlmostEqual(peaks[6] / 12000, 10 ** (-6 / 20), delta=.005)
        self.assertLess(peaks[0], peaks[1])
        self.assertGreater(peaks[-2], peaks[-1])

    def test_mixed_frame_rates(self):
        cache = Path(__file__).resolve().parents[1] / ".motionforge" / "tests"
        cache.mkdir(parents=True, exist_ok=True)
        for fps, source_fps in ((24, 30), (24000 / 1001, 30000 / 1001)):
            with self.subTest(fps=fps), tempfile.TemporaryDirectory(dir=cache) as folder:
                self.compare(Path(folder), fps, source_fps)

    def test_three_two_cadence_stays_editable_and_in_sync(self):
        cache = Path(__file__).resolve().parents[1] / ".motionforge" / "tests"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            self.compare(Path(folder), 24, 24, phase=3)

    def test_short_cuts_do_not_bleed_into_adjacent_frames(self):
        cache = Path(__file__).resolve().parents[1] / ".motionforge" / "tests"
        cache.mkdir(parents=True, exist_ok=True)
        for fps in (25, 30, 60):
            with self.subTest(fps=fps), tempfile.TemporaryDirectory(dir=cache) as folder:
                self.compare(Path(folder), fps, 24, compact=True)
