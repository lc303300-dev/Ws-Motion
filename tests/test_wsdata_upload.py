"""Transfer failure and conflict tests. Never connect to a host."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from motionforge.io import file_digest, writer_lock
from motionforge.wsdata import outbox, upload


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
        self.directory = "WsData/checks"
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
        self.assertEqual(directory, self.directory)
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

    def prepare_order(self):
        self.directory = "WsData/inbox"
        target = self.root / "outputs" / "wsdata" / self.name
        target.parent.mkdir(parents=True)
        self.package.rename(target)
        self.package = target
        self.order = dict(packageId=self.ident, sha256=file_digest(target))
        self.worker = self.enterContext(patch.object(outbox, "start"))
        self.sleep = self.enterContext(patch.object(outbox.time, "sleep"))

    def enqueue(self):
        return outbox.enqueue(self.order, root=self.root)

    def test_default_delivery_receipt_and_deduplication(self):
        self.prepare_order()
        outbox.drain(self.root)
        self.assertFalse(self.remote)  # Only Studio startup discovers old packages.
        self.assertEqual(self.enqueue()["state"], "queued")
        self.worker.assert_called_once()
        self.transport.assert_not_called()
        outbox.drain(self.root)
        receipt, = outbox.status(self.root)["uploads"]
        self.assertEqual(receipt["state"], "verified")
        self.assertTrue(receipt["readback"])
        self.assertEqual(receipt["sha256"], self.order["sha256"])
        self.assertEqual(self.remote, {self.name: self.package.read_bytes()})
        self.assertEqual(self.enqueue()["state"], "verified")
        self.worker.assert_called_once()
        outbox.drain(self.root)
        self.assertEqual(self.writes, 1)

    def test_startup_discovers_old_packages_and_skips_verified(self):
        self.prepare_order()
        folder = self.package.parent
        (folder / "unrelated.wsdata").write_bytes(b"unrelated")
        (folder / "local").mkdir()
        (folder / "local" / ("pkg_" + "2"*32 + ".wsdata")).write_bytes(b"private")
        with patch.object(outbox, "ROOT", self.root):
            outbox.resume()
            self.worker.assert_called_once()
            self.transport.assert_not_called()
            self.assertEqual(len(outbox.status(self.root)["uploads"]), 1)
            outbox.drain(self.root)
            self.assertEqual(self.remote, {self.name: self.package.read_bytes()})
            self.transport.reset_mock()
            with patch.object(outbox, "file_digest", side_effect=AssertionError("reread")):
                outbox.resume()
            self.worker.assert_called_once()
            self.transport.assert_not_called()

    def test_startup_recovers_existing_remote_without_uploading_again(self):
        self.prepare_order()
        self.remote[self.name] = self.package.read_bytes()
        outbox.discover(self.root)
        outbox.drain(self.root)
        receipt, = outbox.status(self.root)["uploads"]
        self.assertEqual((receipt["state"], receipt["action"]), ("verified", "reused"))
        self.assertEqual(self.writes, 0)

    def test_failed_order_recovered_only_after_original_restored(self):
        self.prepare_order()
        outbox.discover(self.root)
        original = self.package.read_bytes()
        self.package.unlink()
        outbox.drain(self.root)
        self.package.write_bytes(b"replacement")
        outbox.discover(self.root)
        outbox.drain(self.root)
        self.transport.assert_not_called()
        self.package.write_bytes(original)
        outbox.discover(self.root)
        outbox.drain(self.root)
        self.assertEqual(self.writes, 1)

    def test_startup_rejects_archive_id_mismatch_before_network(self):
        self.prepare_order()
        self.valid.return_value["packageId"] = "pkg_" + "2"*32
        outbox.discover(self.root)
        outbox.drain(self.root)
        self.transport.assert_not_called()
        self.assertEqual(outbox.status(self.root)["uploads"][0]["state"], "failed")

    def test_offline_retries_then_resume(self):
        self.prepare_order()
        self.worker.side_effect = OSError("cannot spawn")
        self.assertEqual(self.enqueue()["reason"], "worker_unavailable")
        self.transport.side_effect = RuntimeError("offline")
        outbox.drain(self.root)
        self.assertEqual(self.transport.call_count, 3)
        self.assertEqual(outbox.status(self.root)["uploads"][0]["state"], "retry")
        self.worker.side_effect = None
        with patch.object(outbox, "ROOT", self.root):
            outbox.resume()
            self.assertEqual(self.worker.call_count, 2)
            self.transport.side_effect = self.fake
            outbox.drain(self.root)
            outbox.resume()
            self.assertEqual(self.worker.call_count, 2)
        self.assertEqual(self.writes, 1)

    def test_busy_and_replaced_archive(self):
        self.prepare_order()
        self.enqueue()
        path, _ = next(outbox.jobs(self.root))
        with writer_lock(path):
            outbox.drain(self.root)
            self.assertEqual(self.enqueue()["state"], "queued")
        self.package.write_bytes(b"replacement")
        outbox.drain(self.root)
        self.assertEqual(outbox.status(self.root)["uploads"][0]["state"], "failed")
        self.transport.assert_not_called()

    def test_queued_conflict_is_terminal(self):
        self.prepare_order()
        self.remote[self.name] = b"other"
        self.enqueue()
        outbox.drain(self.root)
        self.assertEqual(outbox.status(self.root)["uploads"][0]["state"], "failed")
        self.assertEqual(self.remote[self.name], b"other")
        self.assertEqual(self.writes, 0)
        self.sleep.assert_not_called()

    def test_bad_final_readback_never_marks_verified(self):
        self.prepare_order()
        self.enqueue()

        def corrupt(folder, host, remote, *commands):
            self.fake(folder, host, remote, *commands)
            if commands[0].startswith("ln "):
                (folder / "published").write_bytes(b"truncated")

        self.transport.side_effect = corrupt
        outbox.drain(self.root)
        failed, = outbox.status(self.root)["uploads"]
        self.assertEqual(failed["state"], "failed")
        self.assertNotIn("readback", failed)
        self.transport.side_effect = self.fake
        self.enqueue()
        outbox.drain(self.root)
        receipt, = outbox.status(self.root)["uploads"]
        self.assertEqual((receipt["state"], receipt["action"]), ("verified", "reused"))
        self.assertEqual(self.writes, 1)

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
