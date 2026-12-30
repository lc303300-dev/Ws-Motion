"""The general text lane has no implicit model calls and no automatic retry."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from motionforge import delegation as lane, workspace


class Delegation(TestCase):
    def setUp(self):
        root = lane.ROOT/"tasks/_cache"
        root.mkdir(exist_ok=True)
        self.temp = Path(self.enterContext(TemporaryDirectory(dir=root))).resolve()
        self.enterContext(patch.object(lane, "RUNS", self.temp))
        self.input = dict(base="v1:r7",objective="核对总长",facts=[144,144])
        self.discovery = self.enterContext(patch.object(lane, "discover", return_value=(
            ["mock"], {}, {"model":"mock","effort":"low"})))
        self.run = self.enterContext(patch.object(lane, "_run"))
        self.run.return_value = dict(result=dict(observations=["288"], evidence=["1","2"], unknowns=[]),
                                     usage=dict(input_tokens=2,output_tokens=1))

    def test_cold_read_or_unavailable(self):
        self.assertEqual(lane.receipt("status", "topic")["state"], "unknown")
        self.assertIn("delegation",workspace.global_data("capabilities","",""))
        self.discovery.assert_not_called()
        self.discovery.side_effect = ValueError("unavailable")
        with self.assertRaises(ValueError):
            lane.receipt("run","topic",self.input)
        self.run.assert_not_called()
        self.assertEqual(lane.receipt("status","topic")["state"],"unknown")

    def test_reuse_requires_same_base_and_review(self):
        first = lane.receipt("run","r1",self.input)
        self.assertEqual(first["state"], "reviewRequired")
        self.assertEqual(first, lane.receipt("status","r1"))
        self.assertTrue(lane.receipt("run","r1",self.input)["replayed"])
        self.assertNotIn(self.input["objective"], str(first))
        with self.assertRaises(ValueError):
            lane.receipt("run","r1",dict(self.input,base="v2"))
        self.run.assert_called_once()

    def test_disconnected_and_late_result(self):
        self.run.side_effect = TimeoutError()
        self.assertEqual(lane.receipt("run","r1",self.input)["state"],"unconfirmed")
        self.assertTrue(lane.receipt("run","r1",self.input)["replayed"])

        def late(*args):
            self.assertEqual(lane.receipt("cancel","r2")["state"], "cancelRequested")
            return self.run.return_value
        self.run.side_effect = late
        reply = lane.receipt("run","r2",self.input)
        self.assertEqual(reply["state"],"discarded")
        self.assertEqual(reply["usage"]["output_tokens"],1)
        self.assertNotIn("result", reply)
        self.assertEqual(self.run.call_count, 2)

    def test_no_media_or_secrets_and_strict_result(self):
        for value in ("C:\\client\\private.mp4","data:audio/wav;base64,AA",{"accessToken":"x"},
                      {"nested":[{"sessionToken":"test"}]}, "https://example.invalid/media?sig=private"):
            with self.assertRaises(ValueError):
                lane.receipt("run","r1",dict(self.input,facts=[value]))
        self.run.assert_not_called()
        result = dict(type="item.completed",item=dict(type="agent_message",text=json.dumps(
            self.run.return_value["result"])))
        completed = dict(type="turn.completed",usage=dict(input_tokens=1,password="ignored"))
        raw = "\n".join(map(json.dumps,[result,completed]))
        self.assertEqual(lane.parse(raw)["usage"],{"input_tokens":1})
        for broken in (json.dumps(result),json.dumps(completed),raw+"\n"+raw,
                       raw.replace("agent_message","tool_call")):
            with self.assertRaises(ValueError):
                lane.parse(broken)
