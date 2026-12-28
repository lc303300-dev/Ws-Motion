"""Transfer failure and conflict tests. Never connect to a host."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from motionforge.wsdata import upload


class Transfers(unittest.TestCase):
    def setUp(self):
        scratch = upload.ROOT / "tasks" / "_cache"
        scratch.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.package = self.root / "local file.wsdata"
        self.package.write_bytes(b"test archive only")
        self.ident = "pkg_" + "1"*32
        self.name = self.ident + ".wsdata"
        self.remote = {}
        self.writes = 0
        self.network = patch.object(upload, "batch", side_effect=self.fake)
        self.transport = self.network.start()
        self.addCleanup(self.network.stop)
        validation = patch.object(upload, "verify", return_value={
            "packageId": self.ident, "bytes": self.package.stat().st_size})
        self.valid = validation.start()
        self.addCleanup(validation.stop)

    def fake(self, folder, host, directory, *commands):
        self.assertEqual(host,"macmini-ts")
        self.assertEqual(directory,"WsData/checks")
        for command in commands:
            op, name, *rest = command.split()
            if op in ("-get", "get"):
                if name in self.remote:
                    (folder/rest[0]).write_bytes(self.remote[name])
                elif op == "get":
                    raise RuntimeError("missing file")
            elif op == "put":
                self.writes += 1
                self.remote[rest[0]] = (folder/name).read_bytes()
            elif op == "ln":
                if rest[0] in self.remote:
                    raise RuntimeError("name conflict")
                self.remote[rest[0]] = self.remote[name]
            elif op == "rm":
                del self.remote[name]
            else:
                self.assertEqual((op,name),("chmod","600"))

    def send(self):
        return upload.upload(self.package,host="macmini-ts",root=self.root,check=True)

    def test_publish_and_reuse(self):
        self.assertEqual(self.send()["action"], "uploaded")
        self.assertEqual(self.send()["action"], "reused")
        self.assertEqual(self.remote, {self.name:self.package.read_bytes()})
        self.assertEqual(self.writes, 1)

    def test_conflict(self):
        self.remote[self.name] = b"different content"
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.writes, 0)
        self.assertEqual(self.remote[self.name], b"different content")

    def test_corrupt_staging(self):
        def bad(folder,host,remote,*commands):
            self.fake(folder,host,remote,*commands)
            if commands[0].startswith("put "):
                (folder/"staged").write_bytes(b"truncated")
        self.transport.side_effect = bad
        with self.assertRaises(ValueError):
            self.send()
        self.assertFalse(self.remote)

    def test_interruption_and_retry(self):
        def stop(folder,host,remote,*commands):
            if commands[0].startswith("ln "):
                raise RuntimeError("offline")
            self.fake(folder,host,remote,*commands)
        self.transport.side_effect = stop
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertFalse(self.remote)
        self.transport.side_effect = self.fake
        self.assertEqual(self.send()["action"],"uploaded")

    def test_race_does_not_replace_other_file(self):
        def race(folder,host,remote,*commands):
            if commands[0].startswith("ln "):
                self.remote[self.name] = b"arrived meanwhile"
            self.fake(folder,host,remote,*commands)
        self.transport.side_effect = race
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertEqual(self.remote,{self.name:b"arrived meanwhile"})

    def test_reject_before_network(self):
        with self.assertRaises(ValueError):
            upload.upload(self.package,host="other-host",root=self.root)
        self.valid.return_value["packageId"] = "../escape"
        with self.assertRaises(ValueError):
            self.send()
        self.valid.side_effect = ValueError("broken")
        with self.assertRaises(ValueError):
            self.send()
        self.transport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
