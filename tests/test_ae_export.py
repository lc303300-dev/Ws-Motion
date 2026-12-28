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
    def test_cli_reexport_and_history_keep_existing_aep_and_assets(self):
        from motionforge import __main__ as cli
        from motionforge.studio.export_catalog import list_exports

        seed = Path(__file__).resolve().parents[1] / "tasks/golden/project/alpha.spec.json"
        with tempfile.TemporaryDirectory() as temp, patch.object(cli, "report") as report:
            root = Path(temp).resolve()
            spec = root / "spec.json"
            spec.write_bytes(seed.read_bytes())
            command = ["export-ae", str(spec)]
            self.assertEqual(cli.main(command), 0)
            original = Path(report.call_args.args[0]["aep"])
            original.write_bytes(b"edited in After Effects")
            asset = original.parent / "assets" / "extra.png"
            asset.write_bytes(b"manually added media")
            self.assertEqual(cli.main(command), 0)
            second = Path(report.call_args.args[0]["aep"])
            self.assertEqual(second.parent.name, "direct(1)")
            self.assertEqual({item["path"] for item in list_exports(spec)}, {str(original), str(second)})
            self.assertTrue(second.is_file())
            self.assertEqual(original.read_bytes(), b"edited in After Effects")
            self.assertEqual(asset.read_bytes(), b"manually added media")
            self.assertFalse((second.parent / "assets" / asset.name).exists())
            self.assertEqual(cli.main(command + ["-o", str(root / "交付.aep")]), 0)
            self.assertTrue((root / "交付/交付.aep").is_file())
            with patch.object(runner, "ensure_ae_supported"):
                for name in ("compiled", "compiled(1)"):
                    self.assertEqual(cli.main(command + ["--compile-only"]), 0)
                    manifest = Path(report.call_args.args[0]["manifest"])
                    self.assertEqual(manifest.parent.name, name)
                    self.assertTrue(manifest.is_file())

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
            result = export_direct(resized, root, progress=lambda *update: progress.append(update), editable=False)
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

    def test_named_legacy_removes_intermediates_and_preserves_late_files(self):
        from PIL import Image
        from tests.test_editable_aep import example

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            spec = root / "spec.json"
            spec.touch()
            Image.new("RGB", (16, 16), "teal").save(root / "card.png")
            project = example([dict(id="image", type="image", assetId="card")])

            def simulate(work, afterfx, indices, *, media, **_):
                self.assertNotEqual(work, media)
                self.assertTrue(any((media / "assets").rglob("*.png")))
                self.assertTrue((work / "manifest.json").is_file())
                (work / "native_audit.txt").write_text("native", encoding="utf-8")
                staged = media / ".build-test.aep"
                staged.write_bytes(b"RIFX")
                return {"aep": str(staged)}, work / "verify" / "queue.aep"

            def cancel():
                raise ExportCancelled()

            def build(name, before=None):
                with (
                    patch.object(runner, "ensure_ae_supported"),
                    patch.object(runner, "engine_lock", return_value=nullcontext()),
                    patch.object(runner, "resolve_ae", return_value=("AfterFX.exe", None)),
                    patch.object(runner, "execute", side_effect=simulate),
                ):
                    return runner.build_project(spec, project_override=project, before_publish=before,
                                                output_dir=root / name, exclusive=True)

            with self.assertRaises(ExportCancelled):
                build("取消", cancel)
            self.assertFalse((root / "取消").exists())
            with self.assertRaises(FileExistsError):
                build("新文件", lambda: (root / "新文件/新文件.aep").write_bytes(b"user"))
            self.assertEqual([p.name for p in (root / "新文件").iterdir()], ["新文件.aep"])
            self.assertEqual((root / "新文件/新文件.aep").read_bytes(), b"user")
            result = build("完成")
            self.assertEqual(Path(result["aep"]).name, "完成.aep")
            self.assertEqual({p.name for p in (root / "完成").iterdir()},
                             {"完成.aep", "assets", "export-report.json", "native_audit.txt"})
            self.assertFalse(list(root.glob(".studio-ae-*")))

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
