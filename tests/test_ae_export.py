import tempfile
import unittest
import wave
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from motionforge.ae import runner
from motionforge.ae.direct import export_direct
from motionforge.schema import load_project
from motionforge.schema.project import Asset, Track, Transform
from motionforge.studio.server import ExportCancelled, export_canvas, export_job_snapshot


class AeExportTests(unittest.TestCase):
    def test_eta_is_available_only_while_measured_progress_is_current(self):
        job = {"status": "rendering", "progress": .4, "measuring": True, "_started": 20, "_advanced": 28}
        snapshot = export_job_snapshot(job, 30)
        self.assertEqual(snapshot["etaSeconds"], 10)
        self.assertNotIn("_started", snapshot)
        self.assertIsNone(export_job_snapshot(job, 40)["etaSeconds"])
        self.assertIsNone(export_job_snapshot({**job, "measuring": False}, 30)["etaSeconds"])
        self.assertIsNone(export_job_snapshot({**job, "status": "done"}, 30)["etaSeconds"])

    def test_direct_aep_preserves_animated_layer_and_audio_with_baked_effect(self):
        from py_aep import parse

        seed = Path(__file__).resolve().parents[1] / "tasks/golden/project/alpha.spec.json"
        project = load_project(seed)
        solid = project.compositions["main"].layers[0]
        solid.transform = Transform.model_validate({
            "x": {"k": [{"t": 0, "v": 80, "ease": "ease-out"}, {"t": .3, "v": 120}]},
            "scale": {"k": [{"t": 0, "v": [80, 80], "ease": "ease-out"}, {"t": .3, "v": [100, 100]}]},
        })
        project.assets["tone"] = Asset(type="audio", src="tone.wav")
        project.audio.tracks.append(Track(id="tone", group="SFX", assetId="tone", dur=.4, gainDb=-4, fadeIn=.1))
        resized = export_canvas(project, "720")
        self.assertEqual(resized.meta.renderCanvas.width, 1280)
        self.assertEqual(project.meta.renderCanvas.width, 640)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            with wave.open(str(root / "tone.wav"), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                audio.writeframes(bytes(38400))
            progress = []
            result = export_direct(resized, root, progress=lambda *update: progress.append(update))
            self.assertTrue(any(phase == "packaging" and 0 < done < total
                                for phase, done, total in (item for item in progress if len(item) == 3)))
            readback = parse(Path(result["aep"])).project
            master = next(comp for comp in readback.compositions if comp.width == 1280)
            self.assertTrue(any(layer.name == "tone" and layer.audio_enabled for layer in master.layers))
            source = next(comp for comp in readback.compositions if comp.width == 640)
            animated = next(layer for layer in source.layers if layer.name == "semialpha")
            self.assertEqual(len(animated.transform.scale.keyframes), 2)
            self.assertEqual(len(animated.transform.position.get_separation_follower(0).keyframes), 2)
            self.assertEqual(result["bakedLayers"], ["feather"])

    def test_afterfx_without_aerender_can_build(self):
        with tempfile.TemporaryDirectory() as temp:
            support = Path(temp)
            afterfx = support / "AfterFX.exe"
            afterfx.touch()
            with patch.object(runner, "ensure_ae_supported"):
                self.assertEqual(runner.resolve_ae(support), (afterfx, None))

    def test_direct_cancel_at_publication_preserves_previous_aep(self):
        seed = Path(__file__).resolve().parents[1] / "tasks/golden/project/alpha.spec.json"

        def cancel():
            raise ExportCancelled()

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / "04-deliver" / "after-effects" / "direct"
            output.mkdir(parents=True)
            final = output / "project.aep"
            final.write_bytes(b"previous AEP")
            with self.assertRaises(ExportCancelled):
                export_direct(load_project(seed), root, progress=lambda *args: None, before_publish=cancel)
            self.assertEqual(final.read_bytes(), b"previous AEP")
            self.assertEqual(list(output.glob(".*.aep")), [])

    def test_legacy_cancel_after_sampling_preserves_previous_aep(self):
        def cancel():
            raise ExportCancelled()

        with tempfile.TemporaryDirectory() as temp:
            spec = Path(temp) / "spec.json"
            spec.touch()
            output = Path(temp) / "after-effects"
            frames = output / "verify" / "render-test"
            frames.mkdir(parents=True)
            final, pending = output / "project.aep", output / ".build-test.aep"
            final.write_bytes(b"previous AEP")
            pending.write_bytes(b"new AEP")
            queue = frames / "queue.aep"
            queue.touch()
            with (
                patch.object(runner, "ensure_ae_supported"),
                patch.object(runner, "delivery_directory", return_value=output),
                patch.object(runner, "Compiler"),
                patch.object(runner, "engine_lock", return_value=nullcontext()),
                patch.object(runner, "resolve_ae", return_value=("AfterFX.exe", "aerender.exe")),
                patch.object(runner, "execute", return_value=({"aep": str(pending), "log": "build.log"}, queue)) as execute,
                patch.object(runner, "inspect_build") as inspect,
                patch("motionforge.ae.verify_ae.sample_points", return_value=[0]),
            ):
                with self.assertRaises(ExportCancelled):
                    runner.build_project(spec, inspect=True, project_override=object(), before_publish=cancel)
                self.assertTrue(execute.call_args.kwargs["defer_publish"])
                inspect.assert_called_once()
            self.assertEqual(final.read_bytes(), b"previous AEP")
            self.assertFalse(pending.exists())
            self.assertFalse(frames.exists())

    def test_missing_verification_queue_keeps_aep(self):
        with tempfile.TemporaryDirectory() as temp:
            spec = Path(temp) / "spec.json"
            spec.touch()
            output = Path(temp) / "after-effects"
            output.mkdir()
            aep = output / "project.aep"
            aep.write_bytes(b"RIFX")
            queue = output / "verify" / "queue.aep"
            afterfx, aerender = output / "AfterFX.exe", output / "aerender.exe"
            project = object()
            with (
                patch.object(runner, "ensure_ae_supported"),
                patch.object(runner, "delivery_directory", return_value=output),
                patch.object(runner, "Compiler"),
                patch.object(runner, "engine_lock", return_value=nullcontext()),
                patch.object(runner, "resolve_ae", return_value=(afterfx, aerender)),
                patch.object(runner, "execute", return_value=({"aep": str(aep), "log": "build.log"}, queue)),
                patch("motionforge.ae.verify_ae.sample_points", return_value=[0]),
            ):
                result = runner.build_project(spec, inspect=True, project_override=project)
            self.assertEqual(result["aep"], str(aep))
            self.assertTrue(aep.is_file())
            self.assertFalse(result["verification"]["pass"])
            self.assertIn("build.log", result["verification"]["error"])
            self.assertTrue(Path(result["verification"]["report"]).is_file())
