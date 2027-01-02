"""Synthetic footage and temporary project snapshots for the read-only gateway."""

import json
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import av
import cv2
import numpy as np

from motionforge.core import camera_geometry, camera_motion
from motionforge.schema import Project
from motionforge.studio import camera_analysis as gateway


def video(path, *, fps=25, width=240, height=144, n=30, pts=None, angle=None, flip=False, sar=1, cut=False):
    texture = np.random.default_rng(7).integers(0, 256, (height, width), np.uint8)
    texture = cv2.GaussianBlur(texture, (3, 3), .65)
    with av.open(str(path), "w") as media:
        stream = media.add_stream("png" if angle is not None else "ffv1", rate=fps)
        stream.width, stream.height, stream.pix_fmt = width, height, "gray"
        stream.codec_context.time_base = Fraction(1, 1000)
        stream.codec_context.sample_aspect_ratio = Fraction(sar)
        if angle is not None:
            stream.set_display_rotation(angle, hflip=flip)
        for i in range(n):
            image = np.roll(texture, i, axis=1)
            if cut and i >= n // 2:
                image //= 3
            frame = av.VideoFrame.from_ndarray(image, format="gray")
            frame.time_base = Fraction(1, 1000)
            frame.pts = pts[i] if pts is not None else round(i * 1000 / fps)
            media.mux(stream.encode(frame))
        media.mux(stream.encode())
    return texture


class TestCameraAnalysis(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))).resolve()
        self.path = self.root / "spec.json"
        canvas = dict(width=240, height=144)
        self.doc = dict(schemaVersion="1.0", meta=dict(designCanvas=canvas, renderCanvas=canvas, duration=12, fps=25),
                        assets={"a": dict(type="video", src="a.mkv"), "b": dict(type="video", src="b.mov"),
                                "music": dict(type="audio", src="missing.wav")},
                        compositions=dict(main=dict(**canvas, duration=12, layers=[
                            dict(id="shot", type="video", assetId="a")])),
                        audio=dict(tracks=[dict(id="music", assetId="music", group="BGM", dur=5)]))
        self.ref = dict(assetId="a", start=0, end=1.2)
        self.target = dict(timeline=True, start=0, end=1.2)
        self.frames = []

    def run_report(self, *, ref=None, **options):
        def consume(frames, **kwargs):
            self.frames.append(list(frames))
            return {"status": "measured","flags":[]}

        before = deepcopy(self.doc)
        with patch.object(camera_motion, "measure", side_effect=consume) as measure, \
                patch.object(camera_motion, "compare", return_value=dict(status="compared")):
            result = gateway.report(self.path, self.doc, dict(reference=ref or self.ref, **options))
            self.measure = measure
        self.assertEqual(before, self.doc)
        self.assertFalse(self.path.exists())
        self.assertNotIn(str(self.root), json.dumps(result, allow_nan=False))
        return result

    def test_true_vfr_and_origin_with_half_open_bounds(self):
        pts = [2000 + 40*i + (7 if i % 2 else 0) for i in range(36)]
        video(self.root / "a.mkv", n=36, pts=pts)
        ref = dict(self.ref, start=.08, exclude=[0, 0, .2, .2], subject=[.4, .4, .2, .2])
        result = self.run_report(ref=ref, detail=True)
        self.assertEqual(result["status"], "measured", result)
        clock = result["reference"]["clock"]
        self.assertEqual(clock["originPts"], 2000)
        self.assertEqual(clock["timeBase"], [1, 1000])
        self.assertEqual(clock["ticks"], pts[2:30])
        self.assertEqual([t for t, _ in self.frames[0]], [(p - 2000)/1000 for p in pts[2:30]])
        self.assertEqual(self.measure.call_args.kwargs, dict(detail=True, exclude=ref["exclude"], subject=ref["subject"]))

    def test_long_high_rate_covers_last_frame_and_limits_samples(self):
        video(self.root / "a.mkv", n=720, fps=60, width=96, height=64)
        ref = dict(self.ref, end=12)
        self.doc["meta"]["fps"] = 60
        result = self.run_report(ref=ref, target=dict(self.target, end=12))
        self.assertEqual(result["status"], "compared", result)
        for name, last in (("reference", 11983), ("target", 719)):
            clock = result[name]["clock"]
            self.assertEqual(clock["available"], 720)
            self.assertEqual(clock["samples"], 240)
            self.assertEqual([clock["first"], clock["last"]], [0, last])
            self.assertNotIn("ticks", clock)
        self.assertFalse(self.measure.call_args.kwargs["detail"])

    def test_rotation_mirror_and_focus_use_display_pixels(self):
        source = video(self.root / "b.mov", angle=90, flip=True)
        ref = dict(self.ref, assetId="b", focalWidth=1.25, exclude=[0, 0, .15, .7])
        with patch.object(camera_geometry, "analyze", return_value=dict(status="unknown")) as analyze:
            result = self.run_report(ref=ref)
        a = result["reference"]
        self.assertEqual(a["status"], "measured", a)
        self.assertEqual(a["clock"]["pixels"], [144, 240])
        self.assertEqual(a["clock"]["rotation"], 90)
        self.assertTrue(a["clock"]["mirrored"])
        self.assertEqual(a["geometry"]["status"], "unknown")
        frames = analyze.call_args.args[0]
        self.assertEqual(len(frames), 16)
        self.assertEqual(frames[0][0], 0)
        self.assertEqual(frames[-1][0], 1.16)
        self.assertEqual(analyze.call_args.kwargs, dict(focal=144 * 1.25, exclude=ref["exclude"],
                                                      subject=None, detail=False))
        np.testing.assert_array_equal(frames[0][1], np.fliplr(np.rot90(source)))

    def test_anamorphic_and_independent_focal_lengths(self):
        video(self.root / "a.mkv", width=640, height=360)
        video(self.root / "b.mov", width=480, height=360, angle=-90, sar=Fraction(4, 3))
        with patch.object(camera_geometry, "analyze", return_value=dict(status="unknown")) as fn:
            result = self.run_report(ref=dict(self.ref, focalWidth=1.1),
                                     target=dict(self.ref, assetId="b", focalWidth=1.2))
        self.assertEqual(result["status"], "compared", result)
        self.assertEqual(result["reference"]["clock"]["pixels"], [480, 270])
        self.assertEqual(result["target"]["clock"]["pixels"], [270, 480])
        self.assertEqual([row.kwargs["focal"] for row in fn.call_args_list], [480 * 1.1, 270 * 1.2])

    def test_exact_main_composition_with_overlay_and_trim(self):
        from motionforge.renderer.skia_engine import Renderer
        video(self.root / "a.mkv", n=45)
        layers = self.doc["compositions"]["main"]["layers"]
        layers[0].update(mediaStart=.16, playbackRate=1.2)
        layers.append(dict(id="box", type="solid", width=40, height=35, fill="#FF0022"))
        self.doc["meta"].update(renderCanvas=dict(width=720, height=432))
        result = self.run_report(target=dict(self.target, start=.05), detail=True)
        self.assertEqual(result["status"], "compared", result)
        clock = result["target"]["clock"]
        self.assertEqual(clock["ticks"], list(range(2, 30)))
        self.assertEqual(clock["kind"], "timelineFrame")
        self.assertEqual(clock["pixels"], [480, 288])
        with Renderer(Project.model_validate(self.doc), self.root, streaming=True) as exact:
            for t, gray in self.frames[1][::9]:
                rgba = exact.rgba(t, scale=2/3)
                expected = cv2.cvtColor(np.frombuffer(rgba, np.uint8).reshape(288, 480, 4), cv2.COLOR_RGBA2GRAY)
                np.testing.assert_array_equal(gray, expected)

    def test_offline_and_invalid_reference_skip_target(self):
        with patch.object(av, "open", side_effect=AssertionError("unexpected media")):
            result = self.run_report(target=self.target)
        self.assertEqual(result["reference"]["code"], "offline")
        self.assertEqual(result["target"]["status"], "skipped")
        video(self.root / "a.mkv", n=12)
        result = self.run_report(target=self.target)
        self.assertEqual(result["reference"]["code"], "sparsePts")
        self.assertEqual(result["target"]["status"], "skipped")
        self.assertNotIn("comparison", result)

    def test_only_registered_original_no_proxy_or_audio(self):
        video(self.root / "original.mkv")
        self.doc["assets"]["a"]["sourceKey"] = "f"*24
        with patch("motionforge.studio.source_library.find_video", return_value=self.root / "original.mkv") as lookup, \
                patch.object(av, "open", wraps=av.open) as opened:
            result = self.run_report(target=self.target)
        self.assertEqual(result["status"], "compared", result)
        self.assertEqual(result["reference"]["clock"]["source"], "linkedOriginal")
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(opened.call_count, 2)
        for row in opened.call_args_list:
            self.assertEqual(Path(row.args[0].name), self.root / "original.mkv")
            self.assertTrue(row.args[0].closed)
            self.assertEqual(row.kwargs["options"]["protocol_whitelist"], "none")
        with patch("motionforge.studio.source_library.find_video", return_value=None):
            self.assertEqual(self.run_report()["reference"]["code"], "offline")

    def test_neural_effect_guard_only_within_its_window(self):
        video(self.root / "a.mkv")
        self.doc["adjustments"] = [dict(id="effect", kind="neural", settings={}, start=.6, end=2)]
        result = self.run_report(target=self.target)
        self.assertEqual(result["target"]["code"], "neural")
        self.assertNotIn("comparison", result)
        result = self.run_report(target=dict(self.target, end=.6))
        self.assertEqual(result["status"], "compared", result)
        self.doc["assets"]["b"]["neural"] = dict(sourceId="a", settings={})
        result = self.run_report(ref=dict(self.ref, assetId="b"))
        self.assertEqual(result["reference"]["code"], "neural")

    def test_requested_window_must_fit_even_at_low_fps(self):
        video(self.root / "a.mkv", fps=5, n=4)
        self.assertEqual(self.run_report(ref=dict(self.ref,end=1))["reference"]["code"],"sparsePts")
        self.assertEqual(self.run_report(ref=dict(self.ref,end=.80))["reference"]["status"],"measured")

    def test_calibrated_arc_and_plane_after_pyav_resize(self):
        from tests.test_camera_geometry import F,H,W,_views
        ref=dict(self.ref,end=3,focalWidth=F/W)
        for theta,depth in ((13,"varied"),(-13,"varied"),(0,"flat")):
            with self.subTest(arc=theta,depth=depth):
                with av.open(str(self.root/"a.mkv"),"w") as media:
                    stream=media.add_stream("ffv1",rate=25)
                    stream.width,stream.height,stream.pix_fmt=W,H,"gray"
                    for _,image in _views(arc=theta,count=75,depth=depth):
                        media.mux(stream.encode(av.VideoFrame.from_ndarray(image,format="gray")))
                    media.mux(stream.encode())
                data=gateway.report(self.path,self.doc,dict(reference=ref,detail=True))["reference"]
                self.assertEqual(data["status"],"measured")
                self.assertEqual(data["clock"]["samples"],75)
                self.assertEqual(data["clock"]["pixels"],[480,300])
                geom=data["geometry"]
                if depth=="flat":
                    self.assertEqual(geom["status"],"unknown")
                    self.assertNotIn("three",geom)
                    continue
                self.assertEqual(geom["status"],"relative",geom)
                self.assertAlmostEqual(geom["yawRightDeg"],-theta,delta=.6)
                self.assertEqual(geom["arcEvidence"],"centered_target_consistent")
                self.assertEqual(len(geom["three"]["poses"]),16)

    def test_bad_pts_and_decode_limit_never_become_measurements(self):
        video(self.root / "a.mkv")
        for stamps, expected in (([0, 40, None], "missingPts"), ([0, 40, 40], "nonMonotonicPts")):
            frames = (SimpleNamespace(pts=t, time_base=Fraction(1, 1000), is_corrupt=False) for t in stamps)
            stream = SimpleNamespace(time_base=Fraction(1, 1000), start_time=0)
            with self.assertRaises(gateway._Uncertain) as error:
                list(gateway._checked(frames, stream, dict(decoded=0)))
            self.assertEqual(error.exception.code, expected)
        with patch.object(gateway, "_MAX_DECODE", 10):
            result = self.run_report(target=self.target)
            self.assertEqual(result["reference"]["code"], "decodeLimit")
            self.assertEqual(result["target"]["status"], "skipped")
            result = self.run_report(ref=dict(self.ref, end=.32), target=self.target)
            self.assertEqual(result["target"]["code"], "decodeLimit")
            self.assertNotIn("comparison", result)

    def test_case_is_looked_up_only_after_a_good_reference(self):
        target = dict(case="R001", move=1)
        exemplar = Mock(return_value=dict(status="measured"))
        with patch.dict("sys.modules", {"motionforge.core.camera_library": SimpleNamespace(exemplar=exemplar)}):
            result = self.run_report(target=target)
            self.assertEqual(result["target"]["status"], "skipped")
            exemplar.assert_not_called()
            video(self.root / "a.mkv")
            result = self.run_report(target=target)
            exemplar.assert_called_once_with("R001", 1)
            self.assertEqual(result["status"], "compared", result)
            self.assertEqual(result["target"]["case"], "R001")

    def test_timeline_only_against_portable_case_without_any_footage(self):
        # Build an animated graphic directly from project solids. No registered
        # video or audio files exist in this test project.
        shift = dict(k=[dict(t=0, v=0), dict(t=1.2, v=20)])
        layers = [dict(id="pan", type="null", transform=dict(x=shift))]
        for i in range(60):
            layers.append(dict(id=f"mark{i}", type="solid", parent="pan", width=6+i%5, height=8+i%3,
                               transform=dict(x=8+20*(i%10), y=9+22*(i//10)), fill="#E7A832"))
        self.doc["compositions"]["main"]["layers"] = layers
        options = dict(reference=self.target, target=dict(case="R001", move=1))
        texture = np.random.default_rng(10).integers(0, 256, (144, 240), np.uint8)
        path = camera_motion.measure((i/25, np.roll(texture, i, axis=1)) for i in range(30))
        exemplar = Mock(return_value=path)
        with patch.dict("sys.modules", {"motionforge.core.camera_library": SimpleNamespace(exemplar=exemplar)}), \
                patch.object(av, "open", side_effect=AssertionError("unexpected media")):
            result = gateway.report(self.path, self.doc, options)
            self.assertEqual(result["status"], "compared", result)
            self.assertEqual(result["reference"]["clock"]["decoded"], 0)
            self.assertEqual(result["reference"]["axes"], ["right"])
            self.assertGreater(result["comparison"]["endDelta"][0], 0)
            exemplar.assert_called_once_with("R001", 1)
            exemplar.reset_mock()
            self.doc["compositions"]["main"]["layers"] = []
            result = gateway.report(self.path, self.doc, options)
            self.assertEqual(result["status"], "inconclusive", result)
            self.assertEqual(result["target"]["status"], "skipped")
            self.assertNotIn("comparison", result)
            exemplar.assert_not_called()

    def test_main_and_source_paths_agree_through_offline_cut_entry(self):
        from motionforge.studio import cut_agent
        video(self.root / "a.mkv")
        options = dict(reference=dict(self.ref, focalWidth=1.2), target=self.target, detail=True)
        with patch("motionforge.__main__.resolve_studio_target", return_value=(self.path, "test", self.root)), \
                patch("motionforge.versions.Library", return_value=SimpleNamespace(trashed=set())), \
                patch("motionforge.versions.task_projects", return_value=[]), \
                patch("motionforge.io.read_spec", return_value=self.doc):
            result = cut_agent.execute("test", dict(action="cameraMotion", options=options))
            with self.assertRaisesRegex(ValueError, "版本"):
                cut_agent.execute("test", dict(action="cameraMotion", options=options, fingerprint="old"))
        self.assertEqual(result["status"], "compared", result)
        self.assertEqual(result["projectId"], "test")
        self.assertTrue(result["fingerprint"])
        self.assertEqual(result["reference"]["axes"], ["right"])
        self.assertAlmostEqual(result["reference"]["screen"]["dx"], 29/240, delta=.002)
        self.assertEqual(result["reference"]["geometry"]["status"], "unknown")
        self.assertNotIn("geometry", result["target"])
        self.assertEqual(len(result["target"]["samples"]), 30)
        np.testing.assert_allclose(result["comparison"]["curveRmse"], np.zeros(4), atol=.01)
        self.assertNotIn(str(self.root), json.dumps(result, allow_nan=False))

    def test_discontinuity_keeps_usable_ranges_without_a_false_comparison(self):
        video(self.root / "a.mkv", cut=True)
        options = dict(reference=dict(self.ref, focalWidth=1.2), target=self.target)
        result = gateway.report(self.path, self.doc, options)
        self.assertEqual(result["status"], "inconclusive", result)
        self.assertEqual(result["reference"]["reason"], "cut")
        self.assertEqual(len(result["reference"]["rangesSec"]), 2)
        self.assertNotIn("geometry", result["reference"])
        self.assertEqual(result["target"]["status"], "skipped")
        self.assertNotIn("comparison", result)

    def test_shared_budget_survives_timeline_rewinds(self):
        video(self.root / "a.mkv")
        self.doc["compositions"]["main"]["layers"][0].update(playbackRate=-1)
        with patch.object(gateway, "_MAX_DECODE", 40):
            result = self.run_report(target=self.target)
        self.assertEqual(result["target"]["code"], "decodeLimit", result)
        self.assertEqual(result["target"]["clock"]["decoded"], 40)
        self.assertLess(result["target"]["clock"]["samples"], 30)

    def test_options_checked_before_media_io(self):
        with patch.object(av, "open", side_effect=AssertionError("unexpected IO")):
            with self.assertRaises(ValueError):
                gateway.report(self.path, self.doc, dict(reference=dict(case="R001", move=1)))
            for changes in (dict(assetId="music"), dict(assetId="path/to/file"), dict(path="foo"), dict(start=-1),
                            dict(end=.24), dict(end=12.01), dict(end=float("inf")), dict(timeline=True),
                            dict(subject=["a", 0, 1, 1]), dict(exclude=[.5, 0, .6, 1]), dict(focalWidth=0),
                            dict(focalWidth=True), dict(focalWidth=float("nan")), dict(exclude=[0, 0, 1])):
                with self.assertRaises(ValueError, msg=str(changes)):
                    gateway.report(self.path, self.doc, dict(reference=dict(self.ref, **changes)))
            for target in (dict(case="R001", move=0), dict(case="R001", move=True), dict(case="..", move=1),
                           dict(case="R001", move=1, path=""), dict(timeline=False, start=0, end=1),
                           dict(timeline=1, start=0, end=1), dict(self.target, start=6, end=13)):
                with self.assertRaises(ValueError, msg=str(target)):
                    gateway.report(self.path, self.doc, dict(reference=self.ref, target=target))
            for options in (dict(detail=1), dict(path="foo")):
                with self.assertRaises(ValueError):
                    gateway.report(self.path, self.doc, dict(reference=self.ref, **options))
