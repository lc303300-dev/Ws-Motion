from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import importlib.util
import sys
import wave

from wsmusic import live
from wsmusic.host import MAJOR, TARGET


class Host(TestCase):
    def test_disabled_host_never_connects_and_revocation_stops_an_open_client(self):
        from wsmusic import host
        with TemporaryDirectory() as temp, patch.object(host, "SWITCH", Path(temp)/"ableton"), \
                patch.object(live.socket, "socket") as sock:
            self.assertFalse(host.installation()["enabled"])
            with self.assertRaisesRegex(ValueError, "Ableton"):
                live.execute(SimpleNamespace(live="status"))
            with self.assertRaisesRegex(ValueError, "Ableton"):
                live.Client()
            sock.assert_not_called()
            host.SWITCH.touch()
            with live.Client() as client:
                host.SWITCH.unlink()
                with self.assertRaisesRegex(ValueError, "Ableton"):
                    client.call("status")
            sock.return_value.send.assert_not_called()

    def test_block_non_target_before_command(self):
        for status in [
            {"version": [11, 3], "protocol": 2},
            {"version": [13, 0], "protocol": 2},
            {"version": [12, 4], "protocol": 1},
            {},
            None,
        ]:
            client = object.__new__(live.Client)
            client.host_checked = False
            client._exchange = Mock(return_value=status)
            with self.assertRaises(ValueError):
                client.call("start", target="scratch")
            client._exchange.assert_called_once_with("status")
            self.assertFalse(client.host_checked)

    def test_allowed_and_changed_host(self):
        client = object.__new__(live.Client)
        client.host_checked = False
        client._exchange = Mock(
            side_effect=[dict(protocol=2, version=[12, 4]), 123, dict(protocol=2, version=[11, 3])]
        )
        self.assertEqual(client.call("inspect", track=0), 123)
        with self.assertRaises(ValueError):
            client.call("status")
        self.assertFalse(client.host_checked)

    def test_entrypoint_before_import_or_bind(self):
        file = Path(__file__).resolve().parents[1] / "live/entrypoint.py"
        spec = importlib.util.spec_from_file_location("test_surface.entry", file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        app = Mock()
        idle, active = Mock(), Mock()
        stubs = {
            "Live": SimpleNamespace(Application=SimpleNamespace(get_application=lambda: app)),
            "ableton": ModuleType("ableton"),
            "ableton.v2": ModuleType("ableton.v2"),
            "ableton.v2.control_surface": SimpleNamespace(ControlSurface=idle),
            "test_surface": ModuleType("test_surface"),
            "test_surface.bridge": SimpleNamespace(Surface=active),
        }
        with patch.dict(sys.modules, stubs):
            app.get_major_version.return_value = 11
            self.assertIs(module.create_instance(1), idle.return_value)
            active.assert_not_called()
            app.get_major_version.return_value = MAJOR
            self.assertIs(module.create_instance(2), active.return_value)
            active.assert_called_once_with(2)

    def test_wav_only_plan(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stems").mkdir()

            def stem(name, n):
                with wave.open(str(root / "stems" / name), "wb") as f:
                    f.setparams((2, 3, 48000, n, "NONE", ""))
                    f.writeframes(bytes(n * 6))

            stem("keys.wav", 48000)
            result = live.stem_plan(root, 94)
            self.assertEqual(result["host"], TARGET)
            self.assertAlmostEqual(result["length"], 94 / 60)
            self.assertEqual(len(result["parts"]), 1)
            stem("bass.wav", 47999)
            with self.assertRaisesRegex(ValueError, "equal length"):
                live.stem_plan(root, 94)
