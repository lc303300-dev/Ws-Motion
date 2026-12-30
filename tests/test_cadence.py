"""3:2 captured presentation timestamps, editing clocks and portable handoffs."""

import base64
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import av
import numpy as np
from PIL import Image

from motionforge.core.media_video import VideoClip, generate_proxy, video_details
from motionforge.export.cadence import align_24
from motionforge.export.jianying_zip import export_zip
from motionforge.export.premiere import export_xml
from motionforge.export.seek_copy import make_copy, video_index
from motionforge.io import atomic_json
from motionforge.schema import load_project
from motionforge.studio.media_import import probe_import
from motionforge.studio.source_library import frame, timeline_strip
from scripts.clock_cards import clock_cards


def noop(*args):
    pass


def number(image):
    return int((np.asarray(image)[46, 10::20, 0] > 100) @ (1 << np.arange(8)))


def packets(path):
    with av.open(str(path)) as media:
        result = [[] for _ in media.streams]
        for packet in media.demux():
            if packet.size:
                clock = (packet.pts, packet.dts, packet.duration) if packet.stream.type == "audio" else None
                result[packet.stream.index].append((bytes(packet), clock))
        return result


class SourceClock(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "镜头.mp4"

    def test_import_seek_preview_proxy_and_thumbnails_agree(self):
        for phase, bframes in ((2, 0), (3, 3)):
            with self.subTest(first=phase):
                source = clock_cards(self.source, 145, phase=phase, bframes=bframes)
                asset = probe_import(source, "video", source.name)
                self.assertEqual((asset.duration, asset.fps), (145 / 24, 24))
                for path in (source, generate_proxy(source, self.root / "proxy")):
                    self.assertEqual(video_details(path), ((160, 96), 145 / 24, 24, phase))
                    clip = VideoClip(path)
                    try:
                        for i in [*range(145), 5, 143, 72, 1, 1, 0, 141, 144]:
                            self.assertEqual(number(clip.at(i / 24)), i + 1, (path, i))
                    finally:
                        clip.close()
                    order = [144, 0, 115, 21, 1, 0, 4, 13]
                    data = timeline_strip(path, path.stat().st_mtime_ns, tuple(i / 24 for i in order), path != source)
                    for i, url in zip(order, data, strict=True):
                        with Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))) as image:
                            self.assertEqual(number(image.resize((160, 96))), i + 1)
                for i in (0, 1, 17, 144):
                    for delta in (0., .039):
                        data = frame(source, "video", source.stat().st_mtime_ns, i / 24 + delta, True)
                        with Image.open(io.BytesIO(data)) as image:
                            self.assertEqual(number(image), i + 1)

    def test_one_mismatched_timestamp_and_ordinary_cfr_are_excluded(self):
        for phase in (0, 2, 3):
            with self.subTest(first=phase):
                source = clock_cards(self.source, 145, phase=phase, shift=48)
                self.assertEqual(video_details(source)[3], 0)
                output = self.root / "should-not-exist.mp4"
                with self.assertRaises(ValueError):
                    align_24(source, output)
                self.assertFalse(output.exists())

    def test_copied_audio_timestamps_and_all_packet_bytes(self):
        video = clock_cards(self.root / "video.mp4", 145, phase=3)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "lavfi", "-i",
                        "anoisesrc=a=.025:r=48000:d=6:seed=445", "-c:v", "copy", "-c:a", "aac",
                        str(self.source)], check=True)
        output = align_24(self.source, self.root / "copy.mp4")
        self.assertEqual(video_details(output), ((160, 96), 145 / 24, 24, 0))
        self.assertEqual(packets(self.source), packets(output))
        with self.assertRaises(FileExistsError):
            align_24(self.source, output)
        with self.assertRaises(InterruptedError):
            align_24(self.source, self.root / "cancelled.mp4", lambda: (_ for _ in ()).throw(InterruptedError))

    def test_old_long_gop_24_copy_is_opt_in_and_keeps_every_frame_and_audio_packet(self):
        video = clock_cards(self.root / "video.mp4", 145, phase=3, gop=240)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "lavfi", "-i",
                        "anoisesrc=a=.025:r=44100:d=6.08:seed=445", "-c:v", "copy", "-c:a", "aac",
                        "-movflags", "+faststart", str(self.source)], check=True)
        original = self.source.read_bytes()
        self.assertEqual(video_index(self.source)["seekCopy"], "align")
        with self.assertRaisesRegex(ValueError, "align-24"):
            make_copy(self.source)
        result, inspection = make_copy(self.source, expected="align")
        copied = Path(result["output"])
        self.assertTrue(inspection["pass"])
        self.assertEqual(inspection["seekCopy"]["mode"], "align")
        self.assertTrue(inspection["video"]["shortGop"])
        self.assertEqual(video_details(copied), ((160, 96), 145 / 24, 24, 0))
        self.assertEqual(packets(self.source)[1], packets(copied)[1])
        with av.open(str(copied)) as media:
            actual = [number(f.to_ndarray(format="rgb24")) for f in media.decode(video=0)]
        self.assertEqual(actual, list(range(1, 146)))
        self.assertEqual(self.source.read_bytes(), original)

    def project(self):
        clock_cards(self.source, 49, phase=3)
        size = dict(width=160, height=96)
        shot = dict(type="video", assetId="v", fit="cover")
        cuts = [dict(shot, id="a", out=1), dict(shot, id="b", mediaStart=1, **{"in": 1})]
        path = self.root / "spec.json"
        atomic_json(path, dict(schemaVersion="1.0",
            meta=dict(title="Cadence", fps=24, duration=2, renderCanvas=size, designCanvas=size),
            compositions=dict(main=dict(**size, duration=2, layers=cuts)),
            assets=dict(v=dict(type="video", src=self.source.name, fps=60, duration=2.01667))))
        return path, load_project(path)

    def test_enhancement_input_stays_on_editor_clock_through_cuts_and_holds(self):
        from motionforge.export.cut_fx import prepare_input

        _, project = self.project()
        layer = project.compositions["main"].layers[0]
        for rate, phase, media_start, start, stop in (
                (24, 0, 0, 0, 49), (24, 0, 0, 7, 42), (24, 0, .133, 0, 36),
                (24, 0, .5, 0, 48), (24, 2, .25, 0, 41), (24, 3, .5, 0, 42),
                (30, 0, 0, 0, 36), (25, 0, .25, 1, 38), (15, 0, 0, 0, 45)):
            with self.subTest(rate=rate, phase=phase, offset=media_start, first=start):
                clock_cards(self.source, 49, fps=rate, phase=phase)
                cut = layer.model_copy(update={"mediaStart": media_start, "out": stop / 24})
                output = self.root / "区间.mp4"
                _, _, fps, prepared = prepare_input(project, self.root, cut, start, stop, output,
                                                     None, None, delivery=True)
                self.assertEqual(fps, 24)
                if start == media_start == phase == 0 and stop == 49:
                    self.assertEqual(prepared, self.source)
                with av.open(str(prepared)) as media:
                    self.assertEqual(media.streams.video[0].average_rate, 24)
                    actual = [number(f.to_ndarray(format="rgb24")) for f in media.decode(video=0)]
                expected = [min(49, 1 + int((media_start + i / 24) * rate + 1e-8))
                            for i in range(start, stop)]
                self.assertEqual(actual, expected)

    def test_enhancement_rejects_equal_count_at_wrong_rate_and_retries_encoder_only(self):
        from motionforge.export import cut_fx
        from motionforge.export.process import run_checked

        _, project = self.project()
        layer = project.compositions["main"].layers[0]
        clock_cards(self.source, 49, fps=25)
        with self.assertRaisesRegex(ValueError, "区间"):
            cut_fx._verify_output(self.source, (160, 96, 24), 49, None)
        clock_cards(self.source, 49)
        calls = []

        def encode(args, cancel, cwd):
            calls.append(args[args.index("-c:v") + 1])
            if len(calls) == 1:
                raise RuntimeError("h264_nvenc: unavailable")
            return run_checked(args, cancel, cwd)

        with patch("motionforge.export.ffmpeg_pipe._nvenc_available", return_value=True), \
                patch.object(cut_fx, "run_checked", side_effect=encode):
            *_, output = cut_fx.prepare_input(project, self.root, layer, 5, 17, self.root / "回退.mp4",
                                              None, None, delivery=True)
        self.assertEqual(calls, ["h264_nvenc", "libx264"])
        with av.open(str(output)) as media:
            actual = [number(f.to_ndarray(format="rgb24")) for f in media.decode(video=0)]
        self.assertEqual(actual, list(range(6, 18)))

    def test_aep_contains_editable_aligned_media_and_the_unmodified_original(self):
        from motionforge.ae.direct import export_direct

        _, project = self.project()
        output = self.root / "AE"
        original = self.source.read_bytes()
        for _ in range(2):
            result = export_direct(project, self.root, progress=noop, output_dir=output)
            self.assertEqual(result["bakedLayers"], [])
            entry, = result["alignedSources"]
            self.assertEqual((output / entry["original"]).read_bytes(), original)
            self.assertEqual(packets(output / entry["file"]), packets(self.source))
        self.assertEqual(len(list((output / "assets").glob("*.mp4"))), 2)
        self.assertEqual(self.source.read_bytes(), original)

    def test_premiere_reuses_one_verified_source_and_keeps_trims(self):
        path, project = self.project()
        xml = self.root / "sequence.xml"
        result = export_xml(path, project, xml, noop, noop)
        self.assertEqual(result["isolatedLayers"], [])
        entry, = result["alignedSources"]
        media = Path(result["resources"]) / entry["file"]
        self.assertEqual(packets(media), packets(self.source))
        tree = ET.parse(xml)
        self.assertEqual([node.text for node in tree.findall(".//pathurl")], [media.as_uri()])
        items = tree.findall(".//clipitem")
        self.assertEqual([(int(n.findtext("in")), int(n.findtext("out"))) for n in items], [(0, 24), (24, 48)])
        self.assertTrue(all(n.findtext("rate/timebase") == "24" for n in items))

    @unittest.skipUnless(importlib.util.find_spec("pyJianYingDraft"), "Jianying package unavailable")
    def test_draft_preserves_source_clock_and_includes_original_once(self):
        path, project = self.project()
        target = self.root / "剪映.zip"
        with self.assertRaisesRegex(ValueError, "对齐副本"):
            export_zip(path, project, noop, noop, noop, target=target, include_media=False)
        self.assertFalse(target.exists())
        result = export_zip(path, project, noop, noop, noop, target=target)
        self.assertEqual(result["isolatedLayers"], [])
        self.assertEqual(len(result["alignedSources"]), 1)
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
            entry, = json.loads(archive.read("aligned-sources.json"))
            key = next(k for k in archive.namelist() if k.endswith("/draft_content.json"))
            prefix = key.split("/")[0] + "/"
            self.assertEqual(archive.read(prefix + entry["original"]), self.source.read_bytes())
            payload = json.loads(archive.read(key))
            item, = payload["materials"]["videos"]
            self.assertEqual(item["path"], entry["file"])
            self.assertIn(prefix + entry["file"], archive.namelist())
            self.assertEqual(len([n for n in archive.namelist() if n.endswith(".mp4")]), 2)
            self.assertEqual([s["source_timerange"]["start"] for s in payload["tracks"][0]["segments"]],
                             [0, 1000000])
