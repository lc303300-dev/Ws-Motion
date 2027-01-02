"""Cache correctness, frame identity and random access on synthetic local media."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import gc
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import av
import numpy as np
import skia

from motionforge.core.animation import source_time
from motionforge.core.encoding import seek_interval
from motionforge.core import media_video
from motionforge.core.media_video import VideoClip, proxy_target
from motionforge.core.raster_cache import RasterCache
from motionforge.core.render_plan import needs_sequential_decode, timeline_assets
from motionforge.core.timebase import frame_count
from motionforge.core.timeline import Timeline, evaluate
from motionforge.ae.verify_ae import ssim
from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.verify import difference, still_difference, verify
from motionforge.io import atomic_json, publish_new, publish_with_reports, replace_file
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Project
from motionforge.studio.media_cache import Metadata, ProjectMedia
from motionforge.studio.movie_cache import movie_key
from motionforge.studio.server import Viewport, changed_time_intervals, publish_movie
from motionforge.studio.state import Conflict, ProjectStore, apply_patch
from motionforge.versions import Library


SIZE = {"width": 192, "height": 112}


def document():
    layers = [dict(type="video", assetId="v", id="first", out=1, fit="cover"),
              dict(type="video", assetId="v", id="end", **{"in": 1}, fit="cover"),
              dict(type="video", assetId="unused", id="parked", enabled=False)]
    return dict(schemaVersion="1.0", meta=dict(designCanvas=SIZE, renderCanvas=SIZE, fps=24, duration=2),
                assets={"v": dict(type="video", src="v.mp4"),
                        "unused": dict(type="video", src="unused.mp4")},
                compositions=dict(main=dict(**SIZE, duration=2, layers=layers)))


def movie(path, start, gop=12):
    with av.open(str(path), "w") as container:
        stream = container.add_stream("libx264", rate=24)
        stream.width, stream.height = 182, 102  # Deliberately padded decoder stride.
        stream.codec_context.gop_size = gop
        stream.codec_context.options = {"sc_threshold": "0"}
        for i in range(48):
            value = np.full((102, 182, 3), start + i * 2, dtype=np.uint8)
            container.mux(stream.encode(av.VideoFrame.from_ndarray(value, format="rgb24")))
        container.mux(stream.encode())


class Workdir(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "v.mp4"
        self.path = self.root / "spec.json"
        self.data = document()
        self.project = Project.model_validate(self.data)
        atomic_json(self.path, self.data)


class EditTests(Workdir):
    def test_live_title_tracks_spec_but_honors_explicit_task_metadata(self):
        base = self.root / "test"
        spec = base / "project/spec.json"
        self.data["meta"]["title"] = "一稿"
        atomic_json(spec, self.data)
        library = Library(self.root, {"test": spec})
        self.assertEqual(library.title("test"), "一稿")
        self.data["meta"]["title"] = "二稿"
        atomic_json(spec, self.data)
        self.assertEqual(library.title("test"), "二稿")
        atomic_json(base / "task.json", {"title": "主标题"})
        library = Library(self.root, {"test": spec})
        self.data["meta"]["title"] = "三稿"
        atomic_json(spec, self.data)
        self.assertEqual(library.title("test"), "主标题")

    def test_failing_transaction_and_unmodified_snapshots(self):
        store = ProjectStore(self.path)
        old = store.document
        ops = [dict(op="move", path="/compositions/main/layers/1",
                    **{"from": "/compositions/main/layers/0"}),
               dict(op="add", path="/compositions/main/layers/0/transform", value={"x": 99})]
        with self.assertRaises(Conflict):
            store.edit([*ops, dict(op="test", path="/compositions/main/layers/1/id", value="end")], 0)
        self.assertEqual(old, self.data)
        self.assertEqual(store.revision, 0)
        self.assertFalse(store.undo)
        with self.assertRaises(ValueError):
            store.temporary([dict(op="remove", path="/assets/v")], 0)
        preview, rev = store.temporary(ops, 0)
        self.assertEqual((preview.compositions["main"].layers[0].id, rev), ("end", 0))
        self.assertEqual(store.document, old)
        store.edit(ops, 0)
        ops[1]["value"]["x"] = 7
        changed = deepcopy(store.document)
        self.assertEqual(changed["compositions"]["main"]["layers"][0]["transform"]["x"], 99)
        self.assertEqual(old, self.data)
        store.restore(backwards=True, revision=1)
        self.assertEqual(store.document, self.data)
        store.restore(backwards=False, revision=2)
        self.assertEqual(store.document, changed)
        detached = apply_patch(old, [])
        detached["assets"]["v"]["src"] = "a.mp4"
        self.assertEqual(old, self.data)

    def test_invalidation_on_insert_and_adjustment(self):
        self.data["compositions"]["main"]["layers"].insert(
            0, dict(id="added", type="video", assetId="v", **{"in": .2, "out": .8}))
        new = Project.model_validate(self.data)
        self.assertEqual(changed_time_intervals(self.project, new), [(.2, .8)])
        self.data["adjustments"] = [dict(id="grade", start=1, end=2, kind="lut", lut="grade.cube")]
        self.assertIsNone(changed_time_intervals(new, Project.model_validate(self.data)))

    def test_ram_held_frames_are_counted_once_but_evicted_individually(self):
        viewport = Viewport(self.root, {})
        self.addCleanup(viewport.close)
        a, b = bytes(1024), bytes(1024)
        with patch("motionforge.studio.server.RAM_CACHE_FRAMES", 2):
            viewport._cache_ram(1, {}, a)
            viewport._cache_ram(2, {}, a)
            self.assertEqual(viewport.ram_bytes, 1024)
            viewport._cache_ram(3, {}, b)
            self.assertEqual((list(viewport.ram_frames), viewport.ram_bytes), ([2, 3], 2048))
            viewport._cache_ram(2, {}, b)
            self.assertEqual((viewport.ram_refs, viewport.ram_bytes), ({id(b): 2}, 1024))
        viewport._clear_ram()
        self.assertEqual((viewport.ram_refs, viewport.ram_bytes), ({}, 0))


class SourceTests(Workdir):
    def test_short_windows_file_locks_retry_only_the_atomic_move(self):
        with patch("motionforge.io.os.name", "nt"), patch("motionforge.io.time.sleep") as pause:
            error = PermissionError("temporary reader")
            error.winerror = 32
            with patch("motionforge.io.os.replace", side_effect=[error, None]) as move:
                replace_file("ready", "final")
                self.assertEqual(move.call_count, 2)
                pause.assert_called_once_with(.01)
            with patch("motionforge.io.os.rename", side_effect=[error, FileExistsError()]) as move:
                with self.assertRaises(FileExistsError):
                    publish_new("ready", "late-arrival")
                self.assertEqual(move.call_count, 2)
            with patch("motionforge.io.os.replace", side_effect=error) as move:
                with self.assertRaises(PermissionError):
                    replace_file("ready", "locked")
                self.assertEqual(move.call_count, 5)
                error.winerror = 1314
                with self.assertRaises(PermissionError):
                    replace_file("ready", "denied")
                self.assertEqual(move.call_count, 6)

    def test_ram_cuts_drop_old_decoders_and_keep_proxy_workers_parallel(self):
        movie(self.source, 21)
        original = Viewport(self.root, {})
        proxy = Viewport(self.root, {"v.mp4": self.source})
        self.addCleanup(original.close)
        self.addCleanup(proxy.close)
        expected = original.ram_batch(self.project, 0, 0, 32, "half")
        self.assertEqual(len(original.ram_workers), 1)
        active = original.ram_workers[0][2].videos
        self.assertEqual([key[0][-1] for key in active], ["end"])
        actual = proxy.ram_batch(self.project, 0, 0, 32, "half")
        self.assertGreater(len(proxy.ram_workers), 1)
        self.assertEqual([p[1] for p in expected], [p[1] for p in actual])
        streaming = Renderer(self.project, self.root, streaming=True)
        self.addCleanup(streaming.close)
        for t in (0, 1.1, .1, 1.9):
            streaming.render(t)
            self.assertEqual(len(streaming.videos), 1)

    def test_missing_proxy_only_serializes_visible_windows_and_nested_sources(self):
        comps = self.data["compositions"]
        comps["main"]["layers"][1]["assetId"] = "unused"
        project = Project.model_validate(self.data)
        proxies = {"v": self.source}
        self.assertFalse(needs_sequential_decode(project, proxies, 0, 1))
        self.assertTrue(needs_sequential_decode(project, proxies, .99, 1.5))
        comps["sub"] = comps["main"]
        comps["main"] = dict(**SIZE, duration=2, layers=[
            dict(type="precomp", id="previous", compId="sub", out=.8),
            dict(type="precomp", id="next", compId="sub", **{"in": 1.2})])
        project = Project.model_validate(self.data)
        self.assertFalse(needs_sequential_decode(project, proxies, .8, 1.2))
        self.assertTrue(needs_sequential_decode(project, proxies, 1.2, 2))
        self.assertFalse(needs_sequential_decode(project, dict(proxies, unused=self.source), 1.2, 2))

    def test_direct_multicut_and_unknown_fps_use_the_visible_clip(self):
        movie(self.source, 19)
        with Renderer(self.project, self.root) as renderer, Renderer(self.project, self.root) as reference:
            with patch.object(renderer, "_pixels", side_effect=AssertionError("unexpected frame copy")):
                for t in (1., 0., 1.5, 23/24, 47/24, 1.):
                    for alpha in (False, True):
                        expected = reference._pixels(t, alpha, 1., None, premul=alpha)
                        buf = bytearray([255]) * len(expected)
                        renderer.write_bgra(t, buf, alpha=alpha, premul=alpha)
                        self.assertEqual(renderer._bgra_to_rgba(buf), expected)

    def test_publication_preserves_prior_files_and_separates_qc_results(self):
        out = self.root / "film.mp4"
        out.write_bytes(b"previous")
        pending = self.root / "pending.mp4"
        pending.write_bytes(b"rendered")
        report = self.root / "pending.json"
        report.write_bytes(b"{}")
        with self.assertRaises(FileExistsError):
            publish_with_reports(pending, out, [(report, out.with_suffix(".verify.json"))])
        self.assertFalse(out.with_suffix(".verify.json").exists())
        with self.assertRaisesRegex(ValueError, "音轨"):
            publish_movie(pending, out, {"playable": False, "pass": False, "issues": ["缺少音轨"]})
        flagged, warnings = publish_movie(pending, out, {"playable": True, "pass": False, "issues": ["静帧波动"]})
        self.assertIn("待复核", flagged.name)
        self.assertIn("静帧波动", warnings[0])
        pending.write_bytes(b"new")
        fresh, warnings = publish_movie(pending, out, {"playable": True, "pass": True})
        self.assertEqual(out.read_bytes(), b"previous")
        self.assertEqual(fresh.read_bytes(), b"new")
        self.assertIn(fresh.name, warnings[0])
        self.assertTrue(fresh.with_suffix(".verify.json").is_file())

    def test_repeated_precomp_and_unused_assets(self):
        self.source.write_bytes(b"one")
        scene = self.data["compositions"]
        scene["sub"] = scene["main"]
        scene["main"] = dict(**SIZE, duration=2, layers=[
            dict(type="precomp", id=k, compId="sub") for k in ("left", "right")])
        self.data["assets"]["unused"]["sourceKey"] = "a" * 24
        self.data["assets"]["v"]["inputLut"] = "source.cube"
        scene["sub"]["layers"][0]["grade"] = dict(inputLut="layer.cube")
        self.data["adjustments"] = [dict(id="grade", start=1, end=2, kind="lut", lut="final.cube")]
        for name in ("source.cube", "layer.cube", "final.cube"):
            (self.root / name).write_bytes(b"AAA")
        project = Project.model_validate(self.data)
        self.assertEqual(list(timeline_assets(project)), ["v"])

        def key():
            return movie_key(project, self.root, 25, lambda: None)

        baseline = key()
        self.assertIsNotNone(baseline)
        (self.root / "unused.mp4").write_bytes(b"unused")
        self.assertEqual(baseline, key())
        for name in ("source.cube", "layer.cube", "final.cube", "v.mp4"):
            path = self.root / name
            old = path.read_bytes()
            mtime = path.stat().st_mtime_ns
            path.write_bytes(b"BBB")
            os.utime(path, ns=(mtime, mtime))
            self.assertNotEqual(baseline, key(), name)
            path.write_bytes(old)
            self.assertEqual(baseline, key())

    def test_movie_range_only_hashes_reachable_frames_and_subframe_audio(self):
        self.data["assets"]["sound"] = dict(type="audio", src="sound.wav")
        self.data["audio"] = dict(tracks=[dict(id="tail", assetId="sound", group="SFX", start=.99, dur=.02)])
        self.data["adjustments"] = [dict(id="grade", start=1, end=2, kind="lut", lut="next.cube")]
        self.data["compositions"]["main"]["layers"][1]["assetId"] = "unused"
        project = Project.model_validate(self.data)
        self.source.write_bytes(b"frame")
        sound = self.root / "sound.wav"
        sound.write_bytes(b"sound")
        key = lambda span: movie_key(project, self.root, 25, lambda: None, span)
        self.assertEqual(list(timeline_assets(project, (0, 23))), ["v"])
        self.assertEqual(list(timeline_assets(project, (23, 24))), ["v", "sound"])
        self.assertEqual(list(timeline_assets(project, (24, 25))), ["unused", "sound"])
        first = key((0, 24))
        self.assertIsNotNone(first)
        self.assertIsNone(key((24, 48)))
        (self.root / "unused.mp4").write_bytes(b"next")
        (self.root / "next.cube").write_bytes(b"look")
        self.assertEqual(key((0, 24)), first)
        self.assertIsNotNone(key((24, 48)))
        sound.write_bytes(b"remix")
        self.assertNotEqual(key((0, 24)), first)
        self.assertEqual(key((0, 24)).picture, first.picture)
        self.source.write_bytes(b"other")
        self.assertNotEqual(key((0, 24)).picture, first.picture)

    def test_same_path_lut_and_font_changes_invalidate_visible_media(self):
        self.data["assets"]["v"]["inputLut"] = "camera.cube"
        self.data["fonts"] = dict(title=dict(family="Demo", file="font.ttf", subsetFile="small.ttf"))
        layers = self.data["compositions"]["main"]["layers"]
        layers[0]["grade"] = dict(inputLut="clip.cube")
        layers.append(dict(type="text", id="title", text="A", fontId="title", fontSize=16, fill="#ffffff"))
        self.data["adjustments"] = [dict(kind="lut", id="look", lut="show.cube", start=0, end=2)]
        project = Project.model_validate(self.data)
        inputs = ["camera.cube", "clip.cube", "show.cube", "font.ttf", "small.ttf"]
        for name in inputs:
            (self.root / name).write_bytes(b"AAA")
        media = ProjectMedia(self.root)
        self.assertFalse(media.refresh(project))
        for generation, name in enumerate(inputs, 1):
            path = self.root / name
            mtime = path.stat().st_mtime_ns
            replacement = self.root / "replacement"
            replacement.write_bytes(b"BBB")
            os.utime(replacement, ns=(mtime, mtime))
            replacement.replace(path)
            self.assertTrue(media.refresh(project, force=True), name)
            self.assertEqual(media.proxies.generation, generation)
            self.assertFalse(media.refresh(project, force=True))
        (self.root / "unused.mp4").write_bytes(b"ZZZ")
        self.assertFalse(media.refresh(project, force=True))

    def test_metadata_shared_single_flight_and_replacement(self):
        self.source.write_bytes(b"1")
        cache = Metadata()
        self.addCleanup(cache.close)
        gate, entered = Event(), Event()

        def inspect(path):
            entered.set()
            self.assertTrue(gate.wait(3))
            return path.stat().st_size

        probe = Mock(side_effect=inspect)
        a, b = ProjectMedia(self.root), ProjectMedia(self.root)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(a.describe, self.project, cache, probe)
            self.assertTrue(entered.wait(3))
            second = pool.submit(b.describe, self.project, cache, probe)
            gate.set()
            tokens, info = first.result()
            self.assertEqual((tokens, info), second.result())
        self.assertEqual(info, {"v.mp4": 1})
        probe.assert_called_once_with(self.source)
        self.source.write_bytes(b"12")
        self.assertTrue(a.refresh(self.project, force=True))
        current, info = a.describe(self.project, cache, probe)
        self.assertNotEqual(current, tokens)
        self.assertEqual(info, {"v.mp4": 2})
        self.assertEqual(probe.call_count, 2)

    def test_proxy_reuse_pending_and_replacement(self):
        self.source.write_bytes(b"old")
        folder = self.root / ".cache" / "proxy"
        folder.mkdir(parents=True)
        proxy = proxy_target(self.source, folder)
        proxy.write_bytes(b"finished")
        media = ProjectMedia(self.root)
        self.assertEqual(media.candidates(self.project, 1), [])
        self.assertEqual(media.proxies["v.mp4"], proxy)
        replacement = self.root / "new.mp4"
        replacement.write_bytes(b"new")
        mtime = self.source.stat().st_mtime_ns
        os.utime(replacement, ns=(mtime, mtime))
        replacement.replace(self.source)
        self.assertTrue(media.refresh(self.project, force=True))
        self.assertNotIn("v.mp4", media.proxies)
        self.assertEqual(len(media.candidates(self.project, 1)), 1)
        self.assertEqual(media.candidates(self.project, 1), [])
        media.finished("v.mp4", False)
        self.assertEqual(media.candidates(self.project, 1), [])
        self.assertEqual(media.proxies.generation, 1)

    def test_small_native_clip_skips_background_until_replaced(self):
        movie(self.source, 20)
        media = ProjectMedia(self.root)
        src = self.source.name
        build = Mock(side_effect=AssertionError("unnecessary transcode"))
        self.assertEqual(len(media.candidates(self.project, 1)), 1)
        self.assertIsNone(media.get_proxy(src, self.source, build, build))
        media.finished(src, False)
        media.failed_until.clear()
        self.assertEqual(media.candidates(self.project, 1), [])
        self.assertFalse((self.root / ".cache/proxy").exists())
        self.source.write_bytes(b"replacement")
        media.refresh(self.project, force=True)
        self.assertEqual(len(media.candidates(self.project, 1)), 1)

    def test_background_limit_does_not_block_required_playback_or_reuse(self):
        movie(self.source, 20)
        media = ProjectMedia(self.root)
        src = self.source.name
        args = (src, self.source, media_video.generate_proxy, media_video.generate_alpha_web_proxy)
        cache = self.root / ".cache/proxy"
        cache.mkdir(parents=True)
        other = cache / "another.alpha.webm"
        other.write_bytes(b"keep")
        with (patch.object(media_video, "BACKGROUND_PROXY_BYTES", 4),
              patch("motionforge.studio.media_cache.native_preview", return_value=False)):
            media.refresh(self.project)
            with patch.object(media_video.subprocess, "run") as ff:
                self.assertIsNone(media.get_proxy(*args))
                ff.assert_not_called()
            self.assertEqual(media.candidates(self.project, 1), [])
            result = media.get_proxy(*args, on_demand=lambda _: True)
            self.assertTrue(result.is_file())
            with patch.object(media_video, "PROXY_RESERVE_BYTES", 2**60):
                self.assertEqual(media_video.generate_proxy(self.source, cache, background=True), result)
        self.assertEqual(other.read_bytes(), b"keep")

    def test_budget_cutoff_concurrent_growth_and_low_space_leave_no_partial_file(self):
        movie(self.source, 20)
        cache = self.root / ".cache/proxy"
        target = proxy_target(self.source, cache)
        with patch.object(media_video, "PROXY_RESERVE_BYTES", 2**60), patch.object(media_video.subprocess, "run") as ff:
            with self.assertRaises(media_video.ProxyBudgetExceeded):
                media_video.generate_proxy(self.source, cache)
            ff.assert_not_called()
        with patch.object(media_video, "BACKGROUND_PROXY_BYTES", 1024):
            with self.assertRaises(media_video.ProxyBudgetExceeded):
                media_video.generate_proxy(self.source, cache, background=True)
            self.assertFalse(target.exists())
            self.assertFalse(list(cache.glob("*.tmp.mp4")))

            def concurrent(args, **kwargs):
                Path(args[-1]).write_bytes(b"a" * 512)
                (cache / "other.mp4").write_bytes(b"b" * 768)

            with patch.object(media_video.subprocess, "run", side_effect=concurrent):
                with self.assertRaises(media_video.ProxyBudgetExceeded):
                    media_video.generate_proxy(self.source, cache, background=True)
            self.assertFalse(target.exists())
            self.assertFalse(list(cache.glob("*.tmp.mp4")))
            self.assertEqual((cache / "other.mp4").stat().st_size, 768)

    def test_interrupted_proxy_encoding_discards_only_its_own_temporary(self):
        movie(self.source, 20)
        cache = self.root / ".cache/proxy"
        cache.mkdir(parents=True)
        other = cache / "active.tmp.mp4"
        other.write_bytes(b"another job")

        def interrupted(args, **kwargs):
            Path(args[-1]).write_bytes(b"partial")
            raise subprocess.CalledProcessError(1, args)

        with patch.object(media_video.subprocess, "run", side_effect=interrupted):
            with self.assertRaises(subprocess.CalledProcessError):
                media_video.generate_proxy(self.source, cache, background=True)
        self.assertEqual(list(cache.iterdir()), [other])
        self.assertEqual(other.read_bytes(), b"another job")

    def test_seek_close_preserves_pinned_pixels(self):
        movie(self.source, 20)
        actual, expected = [], []
        for cpu, images in ((False, expected), (True, actual)):
            clip = VideoClip(self.source, cpu_raster=cpu, cache_size=2, interactive=True)
            try:
                for i in [47, 3, 11, 37, 2, 3, 3, 0, 26]:
                    images.append(clip.at(i / 24))
            finally:
                clip.close()
        gc.collect()
        for copied, pinned in zip(expected, actual, strict=True):
            np.testing.assert_array_equal(np.asarray(copied), np.asarray(pinned))
        self.assertGreater(np.asarray(actual[0])[0, 0, 1], np.asarray(actual[1])[0, 0, 1])

    def test_separated_blocks_keep_a_decoder_only_inside_the_same_gop(self):
        movie(self.source, 20, gop=32)
        with av.open(str(self.source)) as file:
            expected = [frame.to_ndarray(format="bgra") for frame in file.decode(video=0)]
        clip = VideoClip(self.source, cpu_raster=True)
        self.addCleanup(clip.close)
        for number, reuse in ((2, True), (15, True), (28, True), (41, False), (5, False),
                              (30, True), (31, True), (32, True), (46, True), (2, False)):
            with self.subTest(frame=number):
                previous = clip.decoder
                frame = clip.at(number / 24)
                self.assertEqual(clip.decoder is previous, reuse)
                np.testing.assert_array_equal(np.asarray(frame), expected[number])

    def test_same_id_substituted_clip(self):
        movie(self.source, 12)
        movie(self.root / "unused.mp4", 142)
        renderer = Renderer(self.project, self.root, preview=True)
        self.addCleanup(renderer.close)
        first = self.project.compositions["main"].layers[0]
        other = first.model_copy(update={"assetId": "unused"})
        a = renderer.clip(first, "same")
        b = renderer.clip(other, "same")
        self.assertIsNot(a, b)
        self.assertIs(a, renderer.clip(first, "same"))
        self.assertLess(np.asarray(a.at(0))[0, 0, 1], np.asarray(b.at(0))[0, 0, 1])

    def test_mp4_seek_index_and_pts(self):
        movie(self.source, 26)
        output = self.root / "delivery.mp4"
        render_project(self.project, self.root, output, use_nvenc=False, bitrate_mbps=4)
        binary = output.read_bytes()
        self.assertGreater(binary.index(b"mdat"), binary.index(b"moov"))
        report = verify(output, self.project)
        self.assertTrue(report["pass"], report)
        self.assertEqual(report["fullDecode"]["frames"], 48)
        self.assertGreaterEqual(report["video"]["keyframes"], 4)
        self.assertLessEqual(report["video"]["maxKeyframeGapFrames"], seek_interval(24))
        self.assertEqual([seek_interval(fps) for fps in (1, 23.976, 59.94, 120)], [1, 12, 30, 30])
        with av.open(str(output)) as reader:
            stream = reader.streams.video[0]
            for i in (47, 11, 33, 26, 0):
                reader.seek(round(i / 24 / stream.time_base), stream=stream)
                first = next(reader.decode(stream))
                self.assertTrue(first.key_frame)
                self.assertIn(round(first.time * 24), range(max(0, i - 11), i + 1))


class PixelsAndStartup(unittest.TestCase):
    def test_nine_decimal_cut_matches_frame_count_and_loop_origin(self):
        for fps in (24, 25, 30, 60, 24000/1001, 30000/1001, 60000/1001, 120, 240):
            with self.subTest(fps=fps):
                t = 2 / fps
                cut = round(t, 9)
                self.assertEqual(frame_count(cut, fps), 2)
                self.assertEqual(frame_count(cut + .000001, fps), 3)
                data = document()
                data["meta"]["fps"] = fps
                layers = data["compositions"]["main"]["layers"]
                layers[0]["out"] = layers[1]["in"] = cut
                layers.extend(dict(type="null", id=f"u{i}", enabled=False) for i in range(18))
                comp = Project.model_validate(data).compositions["main"]
                for states in (evaluate(comp,t), Timeline(comp).at(t)):
                    self.assertEqual([s.layer.id for s in states], ["end"])
                layer = comp.layers[1].model_copy(update=dict(start=.1, loop=True))
                self.assertEqual(source_time(layer,.3,.2,30), 0)

    def test_cut_index_keeps_order_disabled_parent_and_exact_boundaries(self):
        doc = document()
        base = dict(id="rig", type="null", enabled=False, transform={"x": 3})
        for dense in (False, True):
            layers = [dict(type="solid", id=f"s{i}", parent="rig",
                           **{"in": i/100, "out": 2 if dense else (i+2)/100}) for i in reversed(range(100))]
            doc["compositions"]["main"]["layers"] = [base, *layers]
            comp = Project.model_validate(doc).compositions["main"]
            timeline = Timeline(comp)
            self.assertEqual(bool(timeline.times), not dense)
            for t in (-1, 0., .0001, .55, 1., 1.5, .99, .04999, .05, .55, 2.):
                self.assertEqual(timeline.at(t), tuple(evaluate(comp, t)))
                self.assertIs(timeline.at(t), timeline.at(t))

    def test_ssim_bright_patches_and_stripe_edges(self):
        # Constant patches have zero variance, including at high luminance.
        for shape in ((2, 3, 3), (512, 850, 3)):
            a = np.full(shape, 250, dtype=np.uint8)
            c = (255*.01)**2
            self.assertAlmostEqual(ssim(a, a + 1), (2*250*251+c)/(250**2+251**2+c), places=8)
        # A line crossing a stripe boundary contributes the same windows as one inside.
        b, d = a.copy(), a.copy()
        b[310] = 0
        d[120] = 0
        self.assertAlmostEqual(ssim(a, b), ssim(a, d), places=10)
        self.assertLess(ssim(a, b), 1.)

    def test_peak_error_matches_reference_for_all_channels(self):
        rng = np.random.default_rng(51)
        for channels in (3, 4):
            a = rng.integers(0, 256, size=(36, 73, channels), dtype=np.uint8)
            for b in (a, 255 - a, a.clip(8, 247)):
                expected = np.abs(a.astype(np.int16) - b).max(axis=2)
                np.testing.assert_array_equal(difference(a, b), expected)
                self.assertEqual(still_difference(a, b), (int(expected.max()), np.count_nonzero(expected > 8)))

    def test_translucent_tile_matches_native_with_clip_and_transform(self):
        renderer = SimpleNamespace(solid_tiles=RasterCache(2**20))
        for rotation in (0, 45, 90):
            for scale in (1, .5, -1):
                frames = []
                for fast in (False, True):
                    s = skia.Surface(152, 81)
                    c = s.getCanvas()
                    c.clear(0xAAFFEEDD)
                    c.clipRect(skia.Rect.MakeXYWH(7, 9, 130, 60))
                    c.translate(74.5, 39.5)
                    c.rotate(rotation)
                    c.scale(scale, scale)
                    if fast:
                        Renderer._solid(renderer, c, 91.6, 34.5, 0x6F449900)
                    else:
                        c.drawRect(skia.Rect.MakeWH(91.6, 34.5), skia.Paint(Color=0x6F449900))
                    frames.append(np.array(s.makeImageSnapshot()))
                np.testing.assert_array_equal(*frames)
        self.assertGreater(len(renderer.solid_tiles), 0)

    def test_lightweight_cli_stays_lazy(self):
        result = subprocess.run([sys.executable, "-c",
            "import sys; from motionforge.__main__ import parser; parser(); "
            "print(sorted({'av','skia','cv2','numpy','torch'} & sys.modules.keys()))"],
            capture_output=True, encoding="utf-8", check=True)
        self.assertEqual(result.stdout.strip(), "[]")
