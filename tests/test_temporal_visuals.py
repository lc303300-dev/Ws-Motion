"""Tiny synthetic Skia frames. No Studio server, network, or movie export."""
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import av
import numpy as np
from PIL import Image

from motionforge.core.render_plan import active_layers, needs_sequential_decode, timeline_assets
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Project
from motionforge.schema.temporal import has_temporal, transition_windows
from motionforge.studio import visual_edits


SIZE = dict(width=64, height=32)
FPS = 8
EXPOSURE = dict(angle=360, samples=4)


def curve(a, b, start=0, end=.5):
    return {"k": [dict(t=start, v=a), dict(t=end, v=b)]}


def card(key="card", **kw):
    return {"id": key, "type": "solid", "fill": "#FF0000", "width": 8, "height": 8,
            "transform": {"x": curve(0, 32)}, **kw}


def spec(*layers, duration=2, fps=FPS):
    return dict(schemaVersion="1.0", meta=dict(designCanvas=SIZE, renderCanvas=SIZE, fps=fps, duration=duration),
                assets=dict(red=dict(type="image", src="red.png"), blue=dict(type="image", src="blue.png"),
                            camera=dict(type="video", src="clock.mkv", fps=FPS, duration=3)),
                compositions=dict(main=dict(**SIZE, duration=duration, layers=list(layers))))


def picture(renderer, t, alpha=True):
    return np.frombuffer(renderer.rgba(t, alpha=alpha), np.uint8).reshape(32, 64, 4)


def pipe_frames(doc, root, frames):
    project = Project.model_validate(doc)
    result = []
    with Renderer(project, root, streaming=True) as renderer:
        for frame in frames:
            raw = bytearray([73]) * (64 * 32 * 4)
            renderer.write_bgra(frame / FPS, raw, alpha=True, premul=True)
            result.append(bytes(raw))
    return result


class VisualTest(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        cache.mkdir(exist_ok=True, parents=True)
        temp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def renderer(self, doc, **options):
        return self.enterContext(Renderer(Project.model_validate(doc), self.root, **options))

    def clock(self, count=24):
        # A lossless in-memory colour ramp makes each requested source frame observable.
        with av.open(str(self.root / "clock.mkv"), "w") as media:
            stream = media.add_stream("ffv1", rate=FPS)
            stream.width, stream.height, stream.pix_fmt = 64, 32, "bgra"
            data = np.empty((32, 64, 4), np.uint8)
            for i in range(count):
                data[:] = (24, 57, 8 * i, 255)
                for packet in stream.encode(av.VideoFrame.from_ndarray(data, format="bgra")):
                    media.mux(packet)
            for packet in stream.encode():
                media.mux(packet)


class ShutterTests(VisualTest):
    def test_default_off_single_sample_and_static_are_bit_identical(self):
        for transform in (dict(x=curve(0, 32)), dict(x=3, rotation=4, opacity=62)):
            doc = spec(card(transform=transform, fill="#8794DE90"))
            original = self.renderer(doc)
            self.assertFalse(has_temporal(original.project))
            self.assertNotIn("shutter", original.project.model_dump_json())
            configs = [dict(angle=0), dict(samples=1, phase=180)]
            if isinstance(transform["x"], int):
                configs.append(EXPOSURE)
            for config in configs:
                doc["compositions"]["main"]["layers"][0]["shutter"] = config
                altered = self.renderer(doc)
                for t in (0, .25, .5, .625, 1.75):
                    for alpha in (True, False):
                        self.assertEqual(original.rgba(t, alpha=alpha), altered.rgba(t, alpha=alpha))

    def test_exposure_conserves_coverage_and_lights_an_opaque_backdrop_linearly(self):
        doc = spec(card(shutter=EXPOSURE))
        renderer = self.renderer(doc)
        clear = picture(renderer, .25)
        dark = picture(renderer, .25, alpha=False)
        self.assertEqual(clear[0, :, 3].nonzero()[0].tolist(), list(range(13, 27)))
        self.assertLessEqual(abs(int(clear[:, :, 3].sum()) - 8 * 8 * 255), 16)
        self.assertTrue((clear[clear[:, :, 3] > 0, :3] == [255, 0, 0]).all())
        self.assertEqual(clear[0, 15, 3], 128)
        self.assertEqual(dark[0, 15].tolist(), [188, 0, 0, 255])
        self.assertTrue((dark[:, :, 3] == 255).all())
        # The nominal stop pose matches its following hold. The exposures do not.
        self.assertNotEqual(renderer.rgba(.5), renderer.rgba(.625))
        self.assertEqual(renderer.rgba(.625), renderer.rgba(1.75))
        _, boxes = renderer.render(.25, collect_boxes=True)
        self.assertEqual(boxes[0]["vertices"][0], (16, 0))
        with patch("motionforge.renderer.temporal._TILE_PIXELS", 48):
            tiled = picture(self.renderer(doc), .25)
        np.testing.assert_array_equal(tiled, clear)

    def test_cut_clips_at_first_visible_pose_and_preserves_video_rows(self):
        self.clock()
        base = dict(id="bg", type="video", assetId="camera")
        overlay = card(start=.25, shutter=EXPOSURE)
        renderer = self.renderer(spec(base, overlay))
        source = self.renderer(spec(base))
        decoder = renderer.clip(renderer.project.compositions["main"].layers[0], ("main", "bg"))
        with patch.object(decoder, "picture", wraps=decoder.picture) as decode:
            pixels = picture(renderer, .25, alpha=False)
            self.assertEqual(decode.call_count, 1)
        background = picture(source, .25, alpha=False)
        np.testing.assert_array_equal(pixels[8:], background[8:])
        np.testing.assert_array_equal(pixels[:, :16], background[:, :16])
        self.assertFalse(np.array_equal(pixels[:8], background[:8]))
        self.assertEqual(renderer.rgba(.125), source.rgba(.125))

    def test_selected_video_is_held_and_does_not_reuse_a_stale_direct_frame(self):
        self.clock()
        video = dict(id="plate", type="video", assetId="camera", shutter=EXPOSURE,
                     transform=dict(x=curve(-16, 16)))
        renderer = self.renderer(spec(video))
        decoder = renderer.clip(renderer.project.compositions["main"].layers[0], ("main", "plate"))
        raw = bytearray([247]) * (32 * 64 * 4)
        with patch.object(decoder, "picture", wraps=decoder.picture) as decode:
            renderer.write_bgra(.25, raw)
            self.assertEqual(decode.call_count, 1)
        self.assertEqual(raw[128:132], bytes([24, 57, 16, 255]))
        self.assertEqual(raw[:4], bytes([14, 39, 9, 255]))
        np.testing.assert_array_equal(np.frombuffer(raw, np.uint8).reshape(32, 64, 4),
                                      picture(self.renderer(spec(video)), .25, False)[:, :, [2, 1, 0, 3]])

    def test_common_shutter_group_keeps_occluded_paint_hidden_and_parent_rotation(self):
        parent = dict(id="pivot", type="null", enabled=False, transform=dict(x=32, y=10, rotation=curve(-45, 45)))
        back = card("back", parent="pivot", transform=dict(x=12), shutter=EXPOSURE)
        front = dict(back, id="front", fill="#0000FF")
        doc = spec(parent, back, front)
        renderer = self.renderer(doc)
        pixels = picture(renderer, .25)
        self.assertTrue(np.any((pixels[:, :, 3] > 0) & (pixels[:, :, 3] < 255)))
        self.assertEqual(int(pixels[:, :, 0].max()), 0)
        playback = self.renderer(doc, preview=True, playback_edge=64)
        np.testing.assert_array_equal(picture(playback, .25), pixels)
        self.assertEqual(renderer.render(.25, collect_boxes=True)[1][1]["vertices"][0], (44, 10))

    def test_no_adjacent_shot_bleed_and_phase_controls_position(self):
        a = card("A", out=1, width=32, transform=dict(x=curve(-8, 0, .875, 1)), shutter=EXPOSURE)
        b = card("B", start=1, width=32, fill="#0000FF", transform=dict(x=curve(0, 8, 1, 1.125)), shutter=EXPOSURE)
        renderer = self.renderer(spec(a, b))
        self.assertFalse(picture(renderer, .9999)[:, :, 2].any())
        self.assertFalse(picture(renderer, 1)[:, :, 0].any())
        early = picture(self.renderer(spec(card(shutter=dict(EXPOSURE, phase=-180)))), .25)
        late = picture(self.renderer(spec(card(shutter=dict(EXPOSURE, phase=180)))), .25)
        self.assertLess(early[0, :, 3].nonzero()[0].min(), late[0, :, 3].nonzero()[0].min())

    def test_before_first_key_and_after_last_key_have_independent_cacheability(self):
        layer = card(shutter=EXPOSURE, transform=dict(x=curve(0, 32, .5, 1)))
        renderer = self.renderer(spec(layer), preview=True)
        self.assertIsNotNone(renderer.frame_key(.25))
        self.assertIsNone(renderer.frame_key(.5))
        self.assertIsNone(renderer.frame_key(1))
        self.assertIsNotNone(renderer.frame_key(1.125))
        self.assertNotEqual(renderer.rgba(.5), renderer.rgba(.375))
        self.assertNotEqual(renderer.rgba(1), renderer.rgba(1.125))

    def test_transformed_shape_and_mask_have_matching_multi_strip_edges(self):
        shape = dict(id="box", type="shape", path="M0 0H20V14H0Z", fill="#DD66FF",
                     masks=[dict(path="M0 0H11V14H0Z")], shutter=EXPOSURE,
                     transform=dict(x=20, y=8, anchor=[2, 3], rotation=curve(-60, 50),
                                    skew=curve(10, 20), scale=curve([140, 50], [80, 125])))
        doc = spec(shape)
        def premultiplied():
            return np.frombuffer(pipe_frames(doc, self.root, [2])[0], np.uint8).astype(int).reshape(32, 64, 4)
        pixels = premultiplied()
        self.assertTrue((pixels[:, :, 3] > 0).any())
        with patch("motionforge.renderer.temporal._TILE_PIXELS", 512):
            tiled = premultiplied()
        # Changing the *spatial* clip changes Skia's path tessellation slightly.
        # Test visible error, not straight RGB divided by nearly zero alpha.
        error = np.abs(tiled - pixels)
        self.assertLessEqual(int(error.max()), 8)
        self.assertLess(int(error.sum()), 128)

    def test_rejects_unsupported_compositing_and_bad_parameters(self):
        for options in (dict(angle=-1), dict(samples=0), dict(samples=True), dict(samples=17), dict(phase=181),
                        dict(angle="180"), dict(angle=float("nan")), dict(angle=361)):
            with self.assertRaises(ValueError):
                Project.model_validate(spec(card(shutter=options)))
        for attrs in (dict(blend="add"), dict(effects=[dict(type="blur", blur=5)]), dict(type="null")):
            with self.assertRaisesRegex(ValueError, "快门"):
                Project.model_validate(spec(card(shutter=EXPOSURE, **attrs)))
        with self.assertRaisesRegex(ValueError, "跨层遮罩"):
            Project.model_validate(spec(card(shutter=EXPOSURE), card("stencil", blend="stencil-alpha")))


def pair(kind="dissolve", frames=5, *, video=False):
    a = dict(id="A", type="image", assetId="red", out=1, transitionOut=dict(to="B", frames=frames, kind=kind))
    b = dict(id="B", type="image", assetId="blue", start=1, out=2)
    if video:
        a.update(type="video", assetId="camera")
        b.update(type="video", assetId="camera", mediaStart=1.5)
    return a, b


class TransitionTests(VisualTest):
    def setUp(self):
        super().setUp()
        Image.new("RGBA", (64, 32), (255, 0, 0, 255)).save(self.root / "red.png")
        Image.new("RGBA", (64, 32), (0, 0, 255, 255)).save(self.root / "blue.png")

    def test_endpoints_odd_even_and_unmodified_overlay(self):
        a, b = pair()
        overlay = card("overlay", transform={}, fill="#00FF00")
        doc = spec(a, b, overlay)
        renderer = self.renderer(doc)
        odd = transition_windows(renderer.project)[0]
        even = transition_windows(Project.model_validate(spec(*pair(frames=6))))[0]
        self.assertEqual((odd.start, odd.cut, odd.end), (6, 8, 11))
        self.assertEqual((even.start, even.cut, even.end), (5, 8, 11))
        original = deepcopy(doc)
        del original["compositions"]["main"]["layers"][0]["transitionOut"]
        hard = self.renderer(original)
        for i in [0, 4, 5, 6, 10, 11, 15]:
            self.assertEqual(renderer.rgba(i/FPS), hard.rgba(i/FPS))
        for i, rgb in ((7, [225, 0, 137]), (8, [188, 0, 188]), (9, [137, 0, 225])):
            pixels = picture(renderer, i / FPS)
            self.assertEqual(pixels[16, 32].tolist(), [*rgb, 255])
            self.assertEqual(pixels[0, 0].tolist(), [0, 255, 0, 255])
            boxes = renderer.render(i / FPS, collect_boxes=True)[1]
            self.assertEqual([x["id"] for x in boxes], ["A" if i < 8 else "B", "overlay"])
        self.assertEqual(renderer.rgba(1), self.renderer(doc, preview=True, playback_edge=64).rgba(1))
        renderer.replace_project(Project.model_validate(original))
        self.assertEqual(renderer.rgba(1), hard.rgba(1))

    def test_four_wipes_preserve_each_input_exactly_and_never_darken_the_seam(self):
        for name in ("left", "right", "up", "down"):
            with self.subTest(name=name):
                renderer = self.renderer(spec(*pair("wipe-" + name)))
                pixels = picture(renderer, 1)
                self.assertTrue((pixels[:, :, 3] == 255).all())
                self.assertTrue((pixels[:, :, 0] + pixels[:, :, 2] == 255).all())
                axis = 1 if name in {"left", "right"} else 0
                start, end = np.split(pixels, 2, axis=axis)
                if name in {"right", "down"}:
                    start, end = end, start
                self.assertTrue((start[:, :, 0] == 255).all())
                self.assertTrue((end[:, :, 2] == 255).all())

    def test_transparent_mask_and_fractional_alpha_are_premultiplied(self):
        a, b = pair()
        b["masks"] = [dict(path="M0 0H32V32H0Z")]
        b["transform"] = dict(opacity=50)
        pixels = picture(self.renderer(spec(a, b)), 1)
        self.assertEqual(pixels[16, 55].tolist(), [255, 0, 0, 128])
        np.testing.assert_allclose(pixels[16, 10], [213, 0, 156, 191], atol=1)

    def test_handles_follow_the_two_real_clocks_at_speed(self):
        self.clock()
        a, b = pair(video=True)
        a["playbackRate"] = 2
        b.update(mediaStart=.5, playbackRate=.5)
        doc = spec(a, b)
        renderer = self.renderer(doc)
        visual_edits.validate_sources(renderer.project, self.root)
        for frame in (7, 8, 9, 7):
            t = frame / FPS
            pixels = picture(renderer, t)
            self.assertEqual(pixels[0, 0, 3], 255)
            clips = {key[0][1]: clip for key, clip in renderer.videos.items()}
            self.assertAlmostEqual(clips["A"].previous_time, 2 * t)
            self.assertAlmostEqual(clips["B"].previous_time, .5 + (t - 1) * .5)
        self.assertTrue(needs_sequential_decode(renderer.project, {}, .875, 1))
        # Tail = 1 s / 2x = four sequence frames. Only eight frames fit.
        a["transitionOut"]["frames"] = 9
        with self.assertRaisesRegex(ValueError, "最多可做 8 帧"):
            Project.model_validate(doc)
        a["transitionOut"]["frames"] = 5
        b["mediaStart"] = .0625
        with self.assertRaisesRegex(ValueError, "最多可做 3 帧"):
            Project.model_validate(doc)

    def test_changed_or_missing_real_media_is_never_frozen(self):
        a, b = pair(video=True)
        b["mediaStart"] = .25
        doc = spec(a, b)
        project = Project.model_validate(doc)
        with self.assertRaisesRegex(ValueError, "核实"):
            visual_edits.validate_sources(project, self.root)
        self.clock(count=10)
        with self.assertRaisesRegex(ValueError, "最多可做 4 帧"):
            visual_edits.validate_sources(project, self.root)
        with self.assertRaisesRegex(ValueError, "实际视频的转场余量不足"):
            picture(self.renderer(doc), 1)
        del doc["assets"]["camera"]["duration"]
        with self.assertRaisesRegex(ValueError, "视频时长"):
            Project.model_validate(doc)

    def test_refs_overlap_speed_and_unsupported_modes_fail_loudly(self):
        for attrs in (dict(shutter=EXPOSURE), dict(blend="screen"), dict(type="solid"), dict(loop=True),
                      dict(playbackRate=0), dict(playbackRate=-1), dict(timeRemap=curve(0, 1)),
                      dict(enabled=False), dict(start=1.25), dict(start=.875), dict(id="C")):
            a, b = pair(video=True)
            b.update(attrs)
            with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                Project.model_validate(spec(a, b))
        for frames in (1, 2, 3.5, True):
            with self.assertRaises(ValueError):
                Project.model_validate(spec(*pair(frames=frames)))
        a, b = pair()
        with self.assertRaisesRegex(ValueError, "夹层"):
            Project.model_validate(spec(a, card("insert"), b))
        with self.assertRaisesRegex(ValueError, "视频重叠"):
            Project.model_validate(spec(a, b, dict(id="third", type="video", assetId="camera")))
        b.update(out=1.375, transitionOut=dict(to="C", frames=5))
        c = dict(id="C", type="image", assetId="red", start=1.375)
        with self.assertRaisesRegex(ValueError, "转场区间不能重叠"):
            Project.model_validate(spec(a, b, c))
        b["out"] = c["start"] = 1.625
        self.assertEqual(len(transition_windows(Project.model_validate(spec(a, b, c)))), 2)

    def test_partial_reads_include_the_other_side_of_the_cut(self):
        project = Project.model_validate(spec(*pair()))
        for span in ((7, 8), (8, 9), (9, 10)):
            self.assertEqual([layer.id for layer in active_layers(project, span)], ["A", "B"])
            self.assertEqual(set(timeline_assets(project, span)), {"red", "blue"})
        self.assertEqual(set(timeline_assets(project, (0, 6))), {"red"})
        self.assertEqual(set(timeline_assets(project, (11, 13))), {"blue"})
        left, right = pair()
        right.update(type="video", assetId="camera", mediaStart=.5)
        project = Project.model_validate(spec(left, right))
        self.assertTrue(needs_sequential_decode(project, {}, .875, 1))
        self.assertFalse(needs_sequential_decode(project, {}, .5, .75))

    def test_fractional_rate_cut_and_single_sided_hide(self):
        from motionforge.export.movie_range import hide_layers
        rate = 30000 / 1001
        a, b = pair()
        a["out"] = b["start"] = round(30 / rate, 9)
        renderer = self.renderer(spec(a, b, fps=rate))
        self.assertEqual(picture(renderer, 30 / rate)[0, 0].tolist(), [188, 0, 188, 255])
        for key in ("A", "B"):
            with self.assertRaisesRegex(ValueError, "启用"):
                Renderer(hide_layers(renderer.project, {"main": [key]}), self.root)
        hidden = hide_layers(renderer.project, {"main": ["A", "B"]})
        with Renderer(hidden, self.root) as empty:
            self.assertFalse(picture(empty, 30 / rate).any())

    def test_ram_and_encoded_patch_plans_invalidate_across_the_old_and_new_seam(self):
        from motionforge.studio.movie_cache import Picture
        from motionforge.studio.patch_plan import picture_plan
        from motionforge.studio.server import Viewport, changed_time_intervals
        a, b = pair(frames=11)
        doc = spec(a, b, duration=64)
        original = Project.model_validate(doc)
        b["assetId"] = "red"
        revised = Project.model_validate(doc)
        self.assertEqual(changed_time_intervals(original, revised), [(3/8, 2)])
        view = Viewport(self.root, {})
        self.addCleanup(view.close)
        old = view.ram_frame(original, 1, 4)[1]
        self.assertNotEqual(view.ram_frame(revised, 2, 4)[1], old)
        self.assertEqual(view.ram_frame(original, 3, 4)[1], old)
        snapshot = Picture(b"", 10, (0, 512), {}, {}, {}, {})
        plan = picture_plan(original, snapshot)
        self.assertEqual(picture_plan(revised, snapshot).changes(plan), (0, 16))
        del a["transitionOut"]
        cleared = Project.model_validate(doc)
        self.assertEqual(changed_time_intervals(revised, cleared), [(0, 14/8)])

    def test_stable_id_batch_preserves_timing_and_rejects_a_broken_reference(self):
        from motionforge.studio.cut_edits import compile_edits
        a, b = pair()
        del a["transitionOut"]
        doc = spec(a, b, card("flag"))
        doc["assets"]["sound"] = dict(type="audio", src="sound.wav")
        doc["audio"] = dict(tracks=[dict(id="cue", group="SFX", assetId="sound", dur=1.75)])
        before = deepcopy(doc)
        edits = [dict(op="shutter", target="layer:flag", angle=240),
                 dict(op="transition", target="layer:A", to="layer:B", frames=5)]
        revised, _, touched, removed = compile_edits(doc, edits, root=self.root)
        self.assertEqual(doc, before)
        self.assertEqual(touched, ["layer:A", "layer:flag"])
        self.assertEqual(removed, [])
        self.assertEqual(revised["audio"], before["audio"])
        self.assertEqual(revised["meta"], before["meta"])
        with self.assertRaisesRegex(ValueError, "转场目标"):
            compile_edits(revised, [dict(op="delete", target="layer:B")])
        for invalid in (dict(op="shutter", target="flag"), dict(op="transition", target="layer:A", to="B", frames=5),
                        dict(op="shutter", target="layer:flag", clear=True, angle=90)):
            with self.assertRaises(ValueError):
                compile_edits(revised, [invalid])
        clear = [dict(op=item["op"], target=item["target"], clear=True) for item in edits]
        self.assertEqual(compile_edits(revised, clear)[0], before)

    def test_random_seeks_and_windows_spawn_workers_match_one_pass(self):
        self.clock()
        a, b = pair(video=True)
        doc = spec(a, b, card("flag", shutter=EXPOSURE, transform=dict(x=curve(0, 32, .75, 1.25))))
        order = list(range(4, 14))
        reference = pipe_frames(doc, self.root, order)
        sought = [9, 6, 8, 13, 7, 4, 10]
        self.assertEqual(pipe_frames(doc, self.root, sought), [reference[frame - 4] for frame in sought])
        with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
            jobs = [pool.submit(pipe_frames, doc, self.root, block) for block in (order[:4], order[4:])]
            self.assertEqual([frame for job in jobs for frame in job.result(timeout=30)], reference)
