import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import skia

from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import load_project
from motionforge.studio.server import Viewport, changed_time_intervals, create_app
from starlette.websockets import WebSocketDisconnect


def _write_large_png(path: Path, width: int = 2400, height: int = 1600):
    surface = skia.Surface(width, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorSetARGB(255, 45, 110, 190))
    data = surface.makeImageSnapshot().encodeToData(skia.kPNG, 85)
    path.write_bytes(bytes(data))


class PreviewSkiaPerfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mf-skia-perf-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project_dir = self.root / "project"
        self.assets_dir = self.project_dir / "assets"
        self.assets_dir.mkdir(parents=True)
        _write_large_png(self.assets_dir / "big.png", 2400, 1600)

        self.spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Skia Perf Test",
                "designCanvas": {"width": 2560, "height": 1440},
                "renderCanvas": {"width": 2560, "height": 1440},
                "fps": 30,
                "duration": 4.0,
                "backgroundColor": "#101820",
                "transparent": False,
            },
            "fonts": {"ui": {"family": "Arial"}},
            "assets": {"big": {"type": "image", "src": "assets/big.png"}},
            "compositions": {
                "main": {
                    "width": 2560,
                    "height": 1440,
                    "duration": 4.0,
                    "layers": [
                        {
                            "id": "bg-card",
                            "type": "image",
                            "assetId": "big",
                            "in": 0.0,
                            "out": 2.0,
                        },
                        {
                            "id": "tail-solid",
                            "type": "solid",
                            "fill": "#38BDF8",
                            "width": 400,
                            "height": 200,
                            "in": 2.0,
                            "out": 4.0,
                        },
                        {
                            "id": "child-solid",
                            "type": "solid",
                            "parent": "bg-card",
                            "fill": "#F472B6",
                            "width": 100,
                            "height": 100,
                            "in": 0.5,
                            "out": 1.5,
                        },
                    ],
                }
            },
        }
        self.spec_path = self.project_dir / "spec.json"
        self.spec_path.write_text(json.dumps(self.spec, indent=2), encoding="utf-8")

    def _project_from_spec(self, spec_dict):
        self.spec_path.write_text(json.dumps(spec_dict, indent=2), encoding="utf-8")
        return load_project(self.spec_path)

    def test_preview_image_downscales_in_preview_mode_only(self):
        project = load_project(self.spec_path)
        with Renderer(project, self.project_dir, preview=True, playback_edge=480) as preview_r:
            img, original = preview_r.preview_image("big", 480)
            self.assertEqual(original, (2400, 1600))
            self.assertLess(max(img.width(), img.height()), 2400)
            self.assertEqual(max(img.width(), img.height()), 512)

        with Renderer(project, self.project_dir, preview=False) as export_r:
            img, original = export_r.preview_image("big", 480)
            self.assertEqual(original, (2400, 1600))
            self.assertEqual((img.width(), img.height()), (2400, 1600))

    def test_changed_time_intervals(self):
        base = load_project(self.spec_path)

        title_only = json.loads(json.dumps(self.spec))
        title_only["meta"]["title"] = "Renamed"
        self.assertEqual(changed_time_intervals(base, self._project_from_spec(title_only)), [])

        tail_edit = json.loads(json.dumps(self.spec))
        tail_edit["compositions"]["main"]["layers"][1]["fill"] = "#22C55E"
        intervals = changed_time_intervals(base, self._project_from_spec(tail_edit))
        self.assertEqual(intervals, [(2.0, 4.0)])

        parent_edit = json.loads(json.dumps(self.spec))
        parent_edit["compositions"]["main"]["layers"][0]["transform"] = {"x": 50}
        parent_intervals = changed_time_intervals(base, self._project_from_spec(parent_edit))
        self.assertEqual(parent_intervals, [(0.0, 2.0)])

        extended_child = json.loads(json.dumps(parent_edit))
        extended_child["compositions"]["main"]["layers"][2]["out"] = 2.8
        self.assertEqual(changed_time_intervals(base, self._project_from_spec(extended_child)), [(0.0, 2.8)])

        fps_change = json.loads(json.dumps(self.spec))
        fps_change["meta"]["fps"] = 24
        self.assertIsNone(changed_time_intervals(base, self._project_from_spec(fps_change)))

    def test_viewport_ram_batch_and_partial_invalidation(self):
        base = load_project(self.spec_path)
        viewport = Viewport(self.project_dir, {})
        self.addCleanup(viewport.close)

        # Render early frames (0..4 at t=0..0.13s) and late frames (70..74 at t=2.33..2.43s)
        early = viewport.ram_batch(base, 1, 0, 4, "quarter")
        late = viewport.ram_batch(base, 1, 70, 74, "quarter")
        self.assertEqual(len(early), 4)
        self.assertEqual(len(late), 4)
        self.assertEqual([m["frameIndex"] for m, _ in early], [0, 1, 2, 3])
        self.assertEqual([m["frameIndex"] for m, _ in late], [70, 71, 72, 73])

        # Edit only tail-solid (2.0s..4.0s) -> frames 0..3 stay cached, frames 70..73 invalidated
        tail_edit = json.loads(json.dumps(self.spec))
        tail_edit["compositions"]["main"]["layers"][1]["fill"] = "#EF4444"
        updated = self._project_from_spec(tail_edit)
        reused = viewport.ram_batch(updated, 2, 0, 4, "quarter")
        self.assertTrue(all(meta["serverMs"] == 0.0 and meta["revision"] == 2 for meta, _ in reused))
        rebuilt = viewport.ram_batch(updated, 2, 70, 74, "quarter")
        self.assertTrue(all(meta["revision"] == 2 for meta, _ in rebuilt))

    def test_settled_encoding_and_max_edge(self):
        opaque_proj = load_project(self.spec_path)
        viewport = Viewport(self.project_dir, {})
        self.addCleanup(viewport.close)

        meta, binary = viewport.frame(opaque_proj, 1, 0.5, 1.0, max_edge=1280)
        self.assertEqual(meta["mime"], "image/jpeg")
        self.assertTrue(meta["settled"])
        self.assertEqual((meta["width"], meta["height"]), (1280, 720))
        self.assertTrue(binary.startswith(b"\xff\xd8\xff"))

        precise, pixels = viewport.frame(opaque_proj, 1, 0.5, 1.0, max_edge=1280, lossless=True)
        self.assertEqual(precise["mime"], "image/png")
        self.assertTrue(pixels.startswith(b"\x89PNG\r\n\x1a\n"))
        # A quick drag at the same time and size must not use the lossless entry.
        self.assertEqual(viewport.frame(opaque_proj, 1, 0.5, 1.0, max_edge=1280)[1], binary)

        trans_spec = json.loads(json.dumps(self.spec))
        trans_spec["meta"]["transparent"] = True
        trans_proj = self._project_from_spec(trans_spec)
        t_meta, t_binary = viewport.frame(trans_proj, 2, 0.5, 1.0, max_edge=1280)
        self.assertEqual(t_meta["mime"], "image/png")
        self.assertTrue(t_meta["settled"])
        self.assertTrue(t_binary.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_seek_cache_keeps_patch_boxes_and_sizes_separate(self):
        viewport = Viewport(self.project_dir, {})
        self.addCleanup(viewport.close)
        base = load_project(self.spec_path)
        meta, data = viewport.frame(base, 1, .75, 1, max_edge=960)
        with patch.object(Renderer, "render", side_effect=AssertionError("unexpected raster")):
            cached, encoded = viewport.frame(base, 1, .75, 1, max_edge=960)
        self.assertEqual(meta["hitBoxes"], cached["hitBoxes"])
        self.assertIs(data, encoded)
        no_boxes, _ = viewport.frame(base, 1, .75, 1, boxes=False, max_edge=960)
        self.assertEqual(no_boxes["hitBoxes"], [])
        self.assertEqual(viewport.frame(base, 1, .75, 1, max_edge=1280)[0]["width"], 1280)
        temporary = base.model_copy(deep=True)
        temporary.compositions["main"].layers[0].transform.x = 1200
        edited, edited_data = viewport.frame(temporary, 1, .75, 1, max_edge=960)
        self.assertNotEqual(edited["hitBoxes"], cached["hitBoxes"])
        self.assertNotEqual(edited_data, data)
        self.assertEqual(viewport.frame(base, 1, .75, 1, max_edge=960)[1], data)
        with patch("motionforge.studio.server.SEEK_CACHE_FRAMES", 1):
            viewport.frame(base, 1, 1.25, 1, max_edge=960)
            self.assertEqual(len(viewport.seek_frames), 1)

    def test_held_ram_frames_reuse_only_unchanged_pixels(self):
        viewport = Viewport(self.project_dir, {})
        self.addCleanup(viewport.close)
        project = load_project(self.spec_path)
        frames = viewport.ram_batch(project, 0, 13, 17, "sharp")
        self.assertIs(frames[0][1], frames[1][1])
        self.assertNotEqual(frames[1][1], frames[2][1])
        self.assertIs(frames[2][1], frames[3][1])
        self.assertEqual([m["frameIndex"] for m, _ in frames], list(range(13, 17)))

    def test_sparse_plate_preserves_fades_edges_and_hit_boxes(self):
        image = skia.Surface(1920, 1080)
        canvas = image.getCanvas()
        canvas.clear(skia.ColorTRANSPARENT)
        canvas.drawCircle(1432, 801, 104.5, skia.Paint(Color=0xC0803070, AntiAlias=True))
        canvas.drawRect(skia.Rect.MakeXYWH(1301, 7, 1, 1), skia.Paint(Color=0x01FFFFFF))
        (self.assets_dir / "big.png").write_bytes(bytes(image.makeImageSnapshot().encodeToData(skia.kPNG, 90)))
        self.spec["compositions"]["main"]["layers"] = [
            {"id": "title", "type": "image", "assetId": "big", "fit": "contain",
             "transform": {"opacity": {"k": [{"t": 0, "v": 0}, {"t": 1, "v": 100}]}}}
        ]
        project = self._project_from_spec(self.spec)
        with Renderer(project, self.project_dir) as optimized, Renderer(project, self.project_dir) as original:
            with patch.object(original, "_clip_sparse_image"):
                for scale in (.25, .5, .75, 1):
                    for t in (.3, 1):
                        a, boxes = optimized.render(t, scale=scale, collect_boxes=True)
                        b, expected_boxes = original.render(t, scale=scale, collect_boxes=True)
                        self.assertEqual(boxes, expected_boxes)
                        self.assertTrue(a.toarray().tobytes() == b.toarray().tobytes(), (scale, t))
            self.assertTrue(any(optimized.image_clips.values()))

    def test_ram_preview_time_window_includes_last_frame_without_end(self):
        app = create_app(self.spec_path, tasks=self.root)
        endpoint = next(route.endpoint for route in app.routes if route.path == "/ws/viewport")
        received = []

        class Socket:
            headers = query_params = {}
            commands = [
                dict(cmd="ram_preview", tStart=round(119 / 30, 9), requestId=1),
                dict(cmd="ram_preview", tStart=117.1 / 30, tEnd=round(119 / 30, 9), requestId=2),
            ]

            async def accept(self):
                pass

            async def receive_json(self):
                if self.commands:
                    return self.commands.pop(0)
                while sum(m.get("type") == "ram_done" for m in received) < 2:
                    await asyncio.sleep(.005)
                raise WebSocketDisconnect()

            async def send_json(self, message):
                received.append(message)

            async def send_bytes(self, data):
                pass

        with patch.object(Viewport, "frame", return_value=({}, b"")) as draw:
            asyncio.run(asyncio.wait_for(endpoint(Socket()), 5))
        self.assertEqual([c.args[2] for c in draw.call_args_list], [119 / 30, 118 / 30])
        self.assertEqual([m["frames"] for m in received if m.get("type") == "ram_done"], [1, 1])

    def test_leaving_during_playback_stops_the_batch_and_discards_waiting_work(self):
        app = create_app(self.spec_path, tasks=self.root)
        endpoint = next(route.endpoint for route in app.routes if route.path == "/ws/viewport")
        entered, dropped, finished = threading.Event(), threading.Event(), threading.Event()
        received, started = [], []

        def blocked(viewport, *args):
            started.append(args[2])
            entered.set()
            dropped.wait(2)
            finished.set()
            return [({"type": "frame"}, b"image")] * 16

        class Socket:
            headers = query_params = {}
            requests = 0

            async def accept(self):
                pass

            async def receive_json(self):
                self.requests += 1
                if self.requests <= 2:
                    start = 16 * (self.requests - 1)
                    return dict(cmd="ram_preview", frameStart=start, frameEnd=start + 16, requestId=self.requests)
                await asyncio.to_thread(entered.wait, 2)
                dropped.set()
                raise WebSocketDisconnect()

            async def send_json(self, message):
                received.append(message)

            async def send_bytes(self, data):
                received.append(data)

        with patch.object(Viewport, "ram_batch", blocked):
            asyncio.run(asyncio.wait_for(endpoint(Socket()), 6))
        self.assertTrue(finished.is_set())
        self.assertEqual(started, [0])
        self.assertEqual(received, [])

    def test_interactive_seek_can_pass_pending_precache(self):
        app = create_app(self.spec_path, tasks=self.root)
        endpoint = next(route.endpoint for route in app.routes if route.path == "/ws/viewport")
        entered, release = threading.Event(), threading.Event()
        original = Viewport.ram_batch
        received = []

        def delayed(viewport, *args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("seek never overtook prefetch")
            return original(viewport, *args)

        class Socket:
            headers = query_params = {}
            requests = 0

            async def accept(self):
                pass

            async def receive_json(self):
                self.requests += 1
                if self.requests == 1:
                    return dict(cmd="ram_preview", precache=True, frameStart=0, frameEnd=2, requestId=1)
                if self.requests == 2:
                    await asyncio.to_thread(entered.wait, 2)
                    return dict(cmd="seek", scale=1, t=.1, requestId=2, maxEdge=480)
                while not received or not isinstance(received[-1], dict) or received[-1]["type"] != "ram_done":
                    await asyncio.sleep(.005)
                raise WebSocketDisconnect()

            async def send_json(self, message):
                received.append(message)

            async def send_bytes(self, data):
                received.append(data)
                release.set()

        with patch.object(Viewport, "ram_batch", delayed):
            asyncio.run(asyncio.wait_for(endpoint(Socket()), 7))
        self.assertEqual([msg["requestId"] for msg in received if isinstance(msg, dict)], [2, 1, 1, 1])
        self.assertTrue(all(data.startswith(b"\xff\xd8") for data in received[1::2]))

    def test_scaled_video_retains_fine_detail_across_a_fade_and_respects_clip(self):
        import numpy as np
        from motionforge.renderer.layer_drawers import draw_media

        # Every three-column group has one bright stripe. A nearest-neighbor
        # path used to drop all stripes on just the fully opaque frame.
        pixels = np.zeros((90, 144, 4), np.uint8)
        pixels[:, ::3, :3] = 255
        pixels[..., 3] = 255
        info = skia.ImageInfo.Make(138, 90, skia.kBGRA_8888_ColorType, skia.kOpaque_AlphaType)
        source = skia.Image.MakeRasterData(info, pixels, pixels.strides[0])
        for alpha, clip in ((1, False), (.999, False), (.5, False), (1, True)):
            surface = skia.Surface(46, 30)
            canvas = surface.getCanvas()
            canvas.clear(skia.ColorBLACK)
            before = surface.makeImageSnapshot()
            if clip:
                canvas.clipRect(skia.Rect.MakeWH(20, 30))
            canvas.scale(1/3, 1/3)
            paint = None if alpha == 1 else skia.Paint(Alphaf=alpha)
            draw_media(canvas, source, 138, 90, "cover", video=True, paint=paint)
            out = surface.makeImageSnapshot().toarray()
            np.testing.assert_array_equal(before.toarray()[:, :, :3], 0)
            np.testing.assert_allclose(out[:, :20 if clip else 46, :3], round(85*alpha), atol=1)
            np.testing.assert_array_equal(out[:, :, 3], 255)
            if clip:
                np.testing.assert_array_equal(out[:, 20:, :3], 0)

    def test_nested_blends_preserve_backdrop_snapshots_and_parent_opacity(self):
        from contextlib import contextmanager
        import numpy as np
        from motionforge.renderer.blend import blend_canvas

        @contextmanager
        def native(canvas, mode, frame):
            count = canvas.saveLayer(None, skia.Paint(BlendMode=skia.BlendMode.kScreen))
            try:
                yield canvas
            finally:
                canvas.restoreToCount(count)

        def draw(blend, scenario):
            surface = skia.Surface(46, 32)
            canvas = surface.getCanvas()
            canvas.clear(skia.ColorSetARGB(255, 40, 18, 83))
            canvas.save()
            rect = skia.Rect.MakeLTRB(4, 5, 26, 28)
            if scenario == "clip":
                canvas.clipRect(rect)
            if scenario == "mask":
                path = skia.Path()
                path.addCircle(18, 16, 12)
                canvas.clipPath(path, True)
            if scenario in ("layer", "bounded"):
                canvas.saveLayer(rect if scenario == "bounded" else None, skia.Paint(Alphaf=.25))
            frozen = surface.makeImageSnapshot()
            with blend(canvas, "screen", 0) as dst:
                dst.drawColor(skia.ColorSetARGB(210, 12, 85, 100))
                if scenario == "nested":
                    with blend(dst, "screen", 0) as child:
                        child.drawRect(rect, skia.Paint(Color=skia.ColorSetARGB(195, 0, 40, 70)))
            canvas.restoreToCount(1)
            return surface.makeImageSnapshot().toarray(), frozen.toarray()

        for name in ("plain", "clip", "mask", "nested", "layer", "bounded"):
            with self.subTest(scenario=name):
                current, before = draw(blend_canvas, name)
                expected, snapshot = draw(native, name)
                np.testing.assert_array_equal(before, snapshot)
                np.testing.assert_allclose(current, expected, atol=1)

    def test_collapsed_effect_group_uses_its_own_backdrop(self):
        import numpy as np
        size = dict(width=80, height=60)
        spec = self.spec
        spec["meta"].update(designCanvas=size, renderCanvas=size, backgroundColor="#315277")
        group = dict(id="stack", type="precomp", compId="child", transform=dict(opacity=42))
        overlay = dict(id="top", type="solid", fill="#613455", width=40, height=48)
        spec["compositions"] = {
            "main": dict(**size, duration=4, layers=[group]),
            "child": dict(**size, duration=4, layers=[
                dict(id="bottom", type="solid", fill="#A45020"), overlay])}

        def draw(collapse):
            group["collapse"] = collapse
            with Renderer(self._project_from_spec(spec), self.project_dir) as renderer:
                return np.frombuffer(renderer.rgba(0), np.uint8).astype(int)

        for mode in ("screen", "subtract", "linear-light", "add", "multiply"):
            with self.subTest(mode=mode):
                overlay["blend"] = mode
                np.testing.assert_allclose(draw(True), draw(False), atol=1)

    def test_scaled_screen_video_matches_isolated_layer_and_retains_old_snapshot(self):
        import numpy as np
        from motionforge.renderer.blend import blend_canvas
        from motionforge.renderer.layer_drawers import draw_media

        pixels = np.random.default_rng(76).integers(0, 256, (78, 120, 4), dtype=np.uint8)
        pixels[..., 3] = 255
        source = skia.Image.fromarray(pixels, colorType=skia.kBGRA_8888_ColorType,
                                      alphaType=skia.kOpaque_AlphaType)

        def render(opacity, fast, clip=False):
            surface = skia.Surface(80, 52)
            canvas = surface.getCanvas()
            canvas.clear(skia.ColorSetARGB(110, 161, 32, 90))
            before = surface.makeImageSnapshot()
            expected = before.toarray()
            if clip:
                canvas.clipRect(skia.Rect.MakeWH(21, 19))
            canvas.scale(2/3, 2/3)
            if fast:
                done = draw_media(canvas, source, 120, 78, "cover", video=True, screen=opacity)
                self.assertEqual(done, not clip)
            else:
                with blend_canvas(canvas, "screen", 0) as target:
                    target.saveLayer(skia.Rect.MakeWH(120, 78), skia.Paint(Alphaf=opacity))
                    draw_media(target, source, 120, 78, "cover", video=True)
                    target.restore()
            np.testing.assert_array_equal(before.toarray(), expected)
            out = surface.makeImageSnapshot().toarray()
            if clip:
                np.testing.assert_array_equal(out, expected)
            return out

        for opacity in (.05, .33, .5, .88, .999, 1):
            np.testing.assert_array_equal(render(opacity, True), render(opacity, False))
        render(.5, True, clip=True)

    def test_screen_blend_matches_skia_within_1lsb(self):
        import numpy as np
        from motionforge.renderer.blend import blend_canvas

        w, h = 64, 64
        rng = np.random.default_rng(7)
        # Build premultiplied BGRA backdrop and foreground including 0 and 255 extremes
        dst_a = rng.integers(0, 256, (h, w, 1), dtype=np.uint8)
        dst_a[0, 0] = 255
        dst_a[0, 1] = 0
        dst_rgb = (rng.integers(0, 256, (h, w, 3), dtype=np.uint16) * dst_a // 255).astype(np.uint8)
        dst_rgb[0, 0] = 255
        dst_bgra = np.concatenate([dst_rgb, dst_a], axis=2)

        src_a = rng.integers(0, 256, (h, w, 1), dtype=np.uint8)
        src_a[0, 0] = 255
        src_a[0, 1] = 255
        src_rgb = (rng.integers(0, 256, (h, w, 3), dtype=np.uint16) * src_a // 255).astype(np.uint8)
        src_rgb[0, 0] = 255
        src_bgra = np.concatenate([src_rgb, src_a], axis=2)

        info = skia.ImageInfo.Make(w, h, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType)
        src_img = skia.Image.fromarray(src_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)

        fast_surface = skia.Surface.MakeRaster(info)
        fast_surface.getCanvas().drawImage(
            skia.Image.fromarray(dst_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType), 0, 0
        )
        with blend_canvas(fast_surface.getCanvas(), "screen", 0) as c:
            c.drawImage(src_img, 0, 0)

        ref_surface = skia.Surface.MakeRaster(info)
        ref_canvas = ref_surface.getCanvas()
        ref_canvas.drawImage(
            skia.Image.fromarray(dst_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType), 0, 0
        )
        ref_canvas.saveLayer(None, skia.Paint(BlendMode=skia.BlendMode.kScreen))
        ref_canvas.drawImage(src_img, 0, 0)
        ref_canvas.restore()

        fast_arr = fast_surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)
        ref_arr = ref_surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)
        max_diff = int(np.max(np.abs(fast_arr.astype(np.int16) - ref_arr.astype(np.int16))))
        self.assertLessEqual(max_diff, 1)

    def test_needs_precision_preview_allows_static_effects_with_mask_animation(self):
        from motionforge.studio.server import needs_precision_preview

        spec = json.loads(json.dumps(self.spec))
        spec["compositions"]["main"]["layers"] = [
            {
                "id": "masked-img",
                "type": "image",
                "assetId": "big",
                "effects": [{"type": "drop_shadow", "blur": 6, "distance": 3, "opacity": 0.5}],
                "masks": [{"path": {"k": [
                    {"t": 0.0, "v": "M 0 0 L 100 0 L 100 100 Z"},
                    {"t": 1.0, "v": "M 0 0 L 200 0 L 200 100 Z"},
                ]}}],
            },
            {
                "id": "masked-shape",
                "type": "shape",
                "path": "M 0 0 L 100 0 L 100 100 Z",
                "fill": "#ffffff",
                "effects": [{"type": "drop_shadow", "blur": 4, "distance": 2, "opacity": 0.4}],
                "masks": [{"path": {"k": [
                    {"t": 0.0, "v": "M 0 0 L 100 0 L 100 100 Z"},
                    {"t": 1.0, "v": "M 0 0 L 200 0 L 200 100 Z"},
                ]}}],
            },
            {
                "id": "masked-text",
                "type": "text",
                "text": "Hello",
                "fontId": "ui",
                "fontSize": 32,
                "effects": [{"type": "drop_shadow", "blur": 4, "distance": 2, "opacity": 0.4}],
                "masks": [{"path": {"k": [
                    {"t": 0.0, "v": "M 0 0 L 100 0 L 100 100 Z"},
                    {"t": 1.0, "v": "M 0 0 L 200 0 L 200 100 Z"},
                ]}}],
            },
            {
                "id": "anim-fx",
                "type": "image",
                "assetId": "big",
                "effects": [{"type": "blur", "radius": {"k": [{"t": 0.0, "v": 0}, {"t": 1.0, "v": 10}]}}],
                "masks": [{"path": {"k": [
                    {"t": 0.0, "v": "M 0 0 L 100 0 L 100 100 Z"},
                    {"t": 1.0, "v": "M 0 0 L 200 0 L 200 100 Z"},
                ]}}],
            },
        ]
        project = self._project_from_spec(spec)
        layers = {l.id: l for l in project.compositions["main"].layers}
        self.assertFalse(needs_precision_preview(layers["masked-img"]))
        self.assertFalse(needs_precision_preview(layers["masked-shape"]))
        self.assertFalse(needs_precision_preview(layers["masked-text"]))
        self.assertTrue(needs_precision_preview(layers["anim-fx"]))
        from motionforge.schema.project import Layer
        animated = Layer.model_validate(dict(type="shape", id="glow", path="M0 0H3V5Z",
            fill={"k": [{"t": 0, "v": "#ff0000"}, {"t": 1, "v": "#2244cc"}]},
            effects=[{"type": "glow", "radius": 4}]))
        self.assertTrue(needs_precision_preview(animated))
        animated.effects.clear()
        self.assertFalse(needs_precision_preview(animated))

    def test_settled_plateau_and_static_effect_plate_cache(self):
        spec = json.loads(json.dumps(self.spec))
        spec["compositions"]["main"]["layers"] = [
            {
                "id": "p1",
                "type": "image",
                "assetId": "big",
                "effects": [{"type": "drop_shadow", "blur": 4, "distance": 2, "opacity": 0.4}],
                "transform": {"opacity": {"k": [
                    {"t": 0.0, "v": 0.0}, {"t": 0.5, "v": 100.0}, {"t": 3.0, "v": 100.0}, {"t": 3.5, "v": 0.0},
                ]}},
            },
            {
                "id": "p2",
                "type": "image",
                "assetId": "big",
                "effects": [{"type": "drop_shadow", "blur": 4, "distance": 2, "opacity": 0.4}],
                "transform": {"opacity": {"k": [
                    {"t": 0.0, "v": 0.0}, {"t": 0.5, "v": 100.0}, {"t": 3.0, "v": 100.0}, {"t": 3.5, "v": 0.0},
                ]}},
            },
        ]
        project = self._project_from_spec(spec)
        with Renderer(project, self.project_dir, preview=True, playback_edge=960) as renderer:
            renderer.render(1.5, scale=0.25)
            self.assertEqual(len(renderer.playback_plates), 1)
            renderer.render(2.0, scale=0.25)
            self.assertEqual(len(renderer.playback_plates), 1)

    def test_sparse_opaque_blends_preserve_pixels_and_strided_clips(self):
        import numpy as np
        from motionforge.renderer.blend import _FAST_OPAQUE, _composite

        rng = np.random.default_rng(42)
        base = rng.integers(0, 256, (272, 320, 4), dtype=np.uint8)
        base[:, :, 3] = 255
        src = np.zeros_like(base)
        # An off-centre highlight with a faint tail touching the clip edge.
        src[11:35, 25:64] = (20, 33, 84, 90)
        src[7, 20] = (1, 0, 0, 1)
        for mode in _FAST_OPAQUE:
            actual, expected = base.copy(), base.copy()
            _composite(actual[7:268, 20:312], src[7:268, 20:312], mode)
            _composite(expected[7:40, 20:80], src[7:40, 20:80], mode)
            np.testing.assert_array_equal(actual, expected, err_msg=mode)
        blank = np.zeros_like(src)
        _composite(actual, blank, "add")
        np.testing.assert_array_equal(actual, expected)

    def test_add_blend_matches_skia_sksl_within_1lsb(self):
        import numpy as np
        from motionforge.renderer.blend import _shader, blend_canvas

        w, h = 64, 64
        rng = np.random.default_rng(13)
        dst_rgb = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        dst_a = np.full((h, w, 1), 255, dtype=np.uint8)
        dst_rgb[0, 0] = 255
        dst_rgb[0, 1] = 0
        dst_bgra = np.concatenate([dst_rgb, dst_a], axis=2)

        src_a = rng.integers(0, 256, (h, w, 1), dtype=np.uint8)
        src_a[0, 0] = 255
        src_a[0, 1] = 0
        src_a[0, 2] = 128
        src_rgb = (rng.integers(0, 256, (h, w, 3), dtype=np.uint16) * src_a // 255).astype(np.uint8)
        src_rgb[0, 0] = 255
        src_rgb[0, 1] = 0
        src_bgra = np.concatenate([src_rgb, src_a], axis=2)

        info = skia.ImageInfo.Make(w, h, skia.kBGRA_8888_ColorType, skia.kOpaque_AlphaType)
        premul_info = skia.ImageInfo.Make(w, h, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType)
        dst_img = skia.Image.fromarray(dst_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
        src_img = skia.Image.fromarray(src_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)

        for mode in ("add", "linear-dodge"):
            fast_surface = skia.Surface.MakeRaster(info)
            fast_surface.getCanvas().drawImage(dst_img, 0, 0)
            with blend_canvas(fast_surface.getCanvas(), mode, 0) as c:
                c.drawImage(src_img, 0, 0)

            ref_surface = skia.Surface.MakeRaster(info)
            ref_surface.getCanvas().drawImage(dst_img, 0, 0)
            fg_surface = skia.Surface.MakeRaster(premul_info)
            fg_surface.getCanvas().clear(skia.ColorTRANSPARENT)
            fg_surface.getCanvas().drawImage(src_img, 0, 0)
            builder = skia.RuntimeShaderBuilder(_shader(mode))
            builder.setChild("background", ref_surface.makeImageSnapshot().makeShader())
            builder.setChild("foreground", fg_surface.makeImageSnapshot().makeShader())
            ref_surface.getCanvas().drawPaint(skia.Paint(Shader=builder.makeShader(), BlendMode=skia.BlendMode.kSrc))

            fast_arr = fast_surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
            ref_arr = ref_surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
            max_diff = int(np.max(np.abs(fast_arr.astype(np.int16) - ref_arr.astype(np.int16))))
            self.assertLessEqual(max_diff, 1, f"{mode} max_diff={max_diff}")

    def test_fast_blend_modes_match_reference_within_1lsb(self):
        import numpy as np
        from motionforge.renderer.blend import _NATIVE, _shader, blend_canvas

        w, h = 64, 64
        rng = np.random.default_rng(42)
        dst_rgb = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        dst_a = np.full((h, w, 1), 255, dtype=np.uint8)
        dst_rgb[0, 0] = 255
        dst_rgb[0, 1] = 0
        dst_bgra = np.concatenate([dst_rgb, dst_a], axis=2)

        src_a = rng.integers(0, 256, (h, w, 1), dtype=np.uint8)
        src_a[0, 0] = 255
        src_a[0, 1] = 0
        src_a[0, 2] = 128
        src_rgb = (rng.integers(0, 256, (h, w, 3), dtype=np.uint16) * src_a // 255).astype(np.uint8)
        src_rgb[0, 0] = 255
        src_rgb[0, 1] = 0
        src_bgra = np.concatenate([src_rgb, src_a], axis=2)

        info = skia.ImageInfo.Make(w, h, skia.kBGRA_8888_ColorType, skia.kOpaque_AlphaType)
        premul_info = skia.ImageInfo.Make(w, h, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType)
        dst_img = skia.Image.fromarray(dst_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
        src_img = skia.Image.fromarray(src_bgra, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)

        modes = (
            "screen", "add", "linear-dodge", "multiply", "darken", "lighten",
            "subtract", "linear-burn", "difference", "classic-difference",
        )
        for mode in modes:
            fast_surface = skia.Surface.MakeRaster(info)
            fast_surface.getCanvas().drawImage(dst_img, 0, 0)
            with blend_canvas(fast_surface.getCanvas(), mode, 0) as c:
                c.drawImage(src_img, 0, 0)

            ref_surface = skia.Surface.MakeRaster(info)
            ref_canvas = ref_surface.getCanvas()
            ref_canvas.drawImage(dst_img, 0, 0)
            if mode in _NATIVE:
                ref_canvas.saveLayer(None, skia.Paint(BlendMode=getattr(skia.BlendMode, "k" + _NATIVE[mode])))
                ref_canvas.drawImage(src_img, 0, 0)
                ref_canvas.restore()
            else:
                fg_surface = skia.Surface.MakeRaster(premul_info)
                fg_surface.getCanvas().clear(skia.ColorTRANSPARENT)
                fg_surface.getCanvas().drawImage(src_img, 0, 0)
                builder = skia.RuntimeShaderBuilder(_shader(mode))
                builder.setChild("background", ref_surface.makeImageSnapshot().makeShader())
                builder.setChild("foreground", fg_surface.makeImageSnapshot().makeShader())
                ref_canvas.drawPaint(skia.Paint(Shader=builder.makeShader(), BlendMode=skia.BlendMode.kSrc))

            fast_arr = fast_surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
            ref_arr = ref_surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
            max_diff = int(np.max(np.abs(fast_arr.astype(np.int16) - ref_arr.astype(np.int16))))
            self.assertLessEqual(max_diff, 1, f"{mode} max_diff={max_diff}")

    def test_grade_image_returns_bgra_and_caches_same_frame(self):
        import numpy as np
        from motionforge.core import cut_color

        cube = cut_color.build(None, (0.2, 10, 5, 0, 0, 0, 0), None, 0)
        pixels = np.full((32, 32, 4), (100, 120, 140, 255), dtype=np.uint8)
        img = skia.Image.fromarray(pixels, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
        graded1 = cut_color.grade_image(img, cube)
        self.assertEqual(graded1.colorType(), skia.kBGRA_8888_ColorType)
        self.assertTrue(graded1.isOpaque())
        graded2 = cut_color.grade_image(img, cube)
        self.assertIs(graded1, graded2)


if __name__ == "__main__":
    unittest.main()
