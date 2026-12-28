"""Seekable delivery copies must never overwrite, reinterpret, or silently drop source media."""

import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import av
from fastapi import HTTPException

from motionforge import __main__ as cli
from motionforge.export import seek_copy
from motionforge.studio import server
from motionforge.versions import delivery_for


def sample(file, *, gop=500, fps="24", audio=48000, tracks=1, tags=()):
    file.parent.mkdir(parents=True, exist_ok=True)
    args = ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=s=256x144:r=" + fps]
    if tracks:
        args += ["-f", "lavfi", "-i", f"anoisesrc=sample_rate={audio}:a=.03", "-map", "0:v"]
        args += ["-map", "1:a"] * tracks + ["-ac", "2", "-c:a", "aac"]
    subprocess.run([*args, "-t", "2.1", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-g", str(gop),
                    "-threads:v", "2", *tags, str(file)], check=True, encoding="utf-8",
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class SeekCopyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.spec = self.root / "demo/project/spec.json"
        self.spec.parent.mkdir(parents=True)
        self.spec.write_bytes((server.TASKS / "_template/project/spec.json").read_bytes())
        self.folder = delivery_for(self.spec)
        self.source = self.folder / "旧视频 #1.mp4"

    def test_cli_index_only_preserves_packets_and_repeated_output(self):
        sample(self.source, gop=10, fps="30000/1001", audio=44100)
        original = self.source.read_bytes()
        with patch.object(cli, "report") as output:
            command = ["seek-copy", str(self.source)]
            self.assertEqual(cli.main(command + ["--inspect"]), 0)
            self.assertEqual(output.call_args.args[0]["seekCopy"], "index")
            self.assertEqual(list(self.folder.iterdir()), [self.source])
            self.assertEqual(cli.main(command + ["--index-only", "-o", str(self.source)]), 0)
            result = output.call_args.args[0]
        self.assertTrue(result["pass"])
        self.assertEqual(result["mode"], "index")
        copied = Path(result["output"])
        self.assertTrue(copied.name.endswith("(1).mp4"))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertNotIn("seekCopy", seek_copy.video_index(copied))
        self.assertTrue(result["video"]["fastStart"])

    def test_copy_preserves_low_timescale_instead_of_retiming_packets(self):
        sample(self.source, gop=12, tags=["-video_track_timescale", "600"])
        for mode in ("index", "mute"):
            result, report = seek_copy.make_copy(self.source, expected=mode)
            self.assertTrue(report["pass"])
            self.assertEqual(seek_copy.video_index(Path(result["output"]))["timescale"], 600)

    def test_silent_copy_retains_all_video_packets_and_refuses_to_encode(self):
        def video(path):
            with av.open(str(path)) as media:
                return [(p.pts * p.time_base, p.dts * p.time_base, bytes(p)) for p in media.demux(video=0) if p.size]

        sample(self.source, gop=12, fps="30000/1001", tags=["-movflags", "+faststart"])
        original = self.source.read_bytes()
        self.assertTrue(seek_copy.video_index(self.source)["silentCopy"])
        with patch.object(cli, "report") as output:
            self.assertEqual(cli.main(["seek-copy", str(self.source), "--mute"]), 0)
            result = output.call_args.args[0]
        silent = Path(result["output"])
        self.assertTrue(silent.name.endswith("-无声.mp4"))
        self.assertTrue(result["pass"])
        self.assertEqual(result["mode"], "mute")
        with av.open(str(silent)) as media:
            self.assertFalse(media.streams.audio)
        self.assertEqual(video(self.source), video(silent))
        self.assertEqual(original, self.source.read_bytes())
        self.assertFalse(seek_copy.video_index(silent).get("silentCopy"))
        self.assertFalse(json.loads(Path(result["report"]).read_text(encoding="utf-8"))["seekCopy"]["audioCopied"])
        old = self.folder / "old.mp4"
        sample(old)
        for source in [silent, old]:
            with self.assertRaisesRegex(ValueError, "无声副本"):
                seek_copy.make_copy(source, expected="mute")

    def test_long_gop_reencodes_video_alone_and_keeps_audio_and_frame_clock(self):
        sample(self.source, fps="24000/1001", tags=["-vf", "setparams=colorspace=bt709:color_trc=bt709:color_primaries=bt709",
                                                  "-movflags", "+faststart"])
        original = self.source.read_bytes()
        old = seek_copy.video_index(self.source)
        self.assertEqual((old["keyframes"], old["seekCopy"]), (1, "encode"))
        with self.assertRaises(ValueError):
            seek_copy.make_copy(self.source, expected="index")
        result, verified = seek_copy.make_copy(self.source)
        self.assertTrue(verified["pass"])
        self.assertTrue(verified["video"]["shortGop"])
        self.assertTrue(verified["video"]["fastStart"])
        self.assertEqual(verified["audio"]["codec"], "aac")
        self.assertEqual(verified["fullDecode"]["frames"], old["frames"])
        self.assertEqual(verified["fullDecode"]["timestampErrors"], 0)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(json.loads(Path(result["report"]).read_text(encoding="utf-8"))["seekCopy"]["mode"], "encode")

    def test_no_silent_conversion_of_hdr_multitrack_or_replaced_source(self):
        for name, opts in (("hdr", {"tags": ["-vf", "setparams=color_trc=smpte2084"]}), ("many", {"tracks": 2})):
            source = self.folder / f"{name}.mp4"
            sample(source, **opts)
            self.assertNotIn("seekCopy", seek_copy.video_index(source))
            with self.assertRaises(ValueError):
                seek_copy.make_copy(source)
        sample(self.source, tracks=0)
        def change(phase, *args):
            if phase == "finalizing":
                self.source.write_bytes(b"a replacement")
        with self.assertRaisesRegex(ValueError, "变化"):
            seek_copy.make_copy(self.source, report=change)
        self.assertEqual(self.source.read_bytes(), b"a replacement")
        self.assertEqual(len(list(self.folder.iterdir())), 3)

    def test_scoped_queue_cancellation_and_duplicate(self):
        sample(self.source)
        original = self.source.read_bytes()
        app = server.create_app(self.spec, tasks=self.root)
        routes = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        submit = routes["/api/exports/seek-copy"]
        body = server.SeekCopy(relPath=self.source.name, mtime=self.source.stat().st_mtime, mode="encode")
        for update, code in (({"mode": "index"}, 409), ({"mtime": 0}, 409), ({"relPath": "../x.mp4"}, 404)):
            with self.assertRaises(HTTPException) as e:
                submit(body.model_copy(update=update), "demo")
            self.assertEqual(e.exception.status_code, code)
        started, release = threading.Event(), threading.Event()

        def delay(*args, **kwargs):
            started.set()
            release.wait(5)
            args[1]()  # cancellation callback
            raise AssertionError("expected cancellation")

        with patch.object(seek_copy, "run_checked", side_effect=delay):
            job = submit(body, "demo")["jobId"]
            try:
                self.assertTrue(started.wait(4))
                with self.assertRaises(HTTPException) as e:
                    submit(body, "demo")
                self.assertEqual(e.exception.status_code, 409)
                self.assertEqual(routes["/api/export/{job_id}/cancel"](job)["status"], "cancelling")
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = routes["/api/export/{job_id}"](job)
                if state["status"] in server.EXPORT_FINISHED:
                    break
                time.sleep(.01)
            self.assertEqual(state["status"], "cancelled", state)
        self.assertEqual(list(self.folder.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), original)
