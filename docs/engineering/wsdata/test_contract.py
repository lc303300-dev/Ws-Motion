"""Run with python docs/engineering/wsdata/test_contract.py. Only fixtures are used."""
import json
from pathlib import Path
import unittest

from contract import Snapshot, ValidationError, parse_snapshot

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE/name).read_text(encoding="utf-8"))


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.data = load("example.json")

    def invalid(self):
        with self.assertRaises(ValidationError):
            Snapshot.model_validate_json(json.dumps(self.data))

    def test_example(self):
        s = Snapshot.model_validate_json(json.dumps(self.data))
        self.assertEqual(s, Snapshot.model_validate_json(s.model_dump_json()))
        self.assertNotEqual(s.shots[0].takes[0].asset, s.placements[0].asset)

    def test_schema(self):
        self.assertEqual(load("snapshot.schema.json"), Snapshot.model_json_schema())

    def test_repeat_key(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            parse_snapshot(b'{"child":{"name":0,"name":1}}')

    def test_duplicate(self):
        self.data["assets"][0]["id"] = "p_a"
        self.invalid()

    def test_cycle(self):
        self.data["assets"][1].update(source="a_fx", operation="crop")
        self.invalid()

    def test_unknown_asset(self):
        self.data["placements"][0]["asset"] = "a_missing"
        self.invalid()

    def test_failed_selection(self):
        self.data["shots"][0]["selected"] = "t_two"
        self.invalid()

    def test_range(self):
        self.data["placements"][0]["frames"] = [0, 97]
        self.invalid()

    def test_source_range(self):
        self.data["placements"][0]["anchors"][-1][1] = 193
        self.invalid()

    def test_grid(self):
        self.data["samples"][1]["ticks"].pop()
        self.invalid()

    def test_source_end_is_exclusive(self):
        self.data["samples"][1]["ticks"][-1] = 192
        self.invalid()

    def test_pass_needs_evidence(self):
        self.data["outputs"][0]["state"] = "approved"
        self.invalid()

    def test_unknown_is_not_false(self):
        self.data["facts"][-1]["value"] = False
        self.invalid()

    def test_inference(self):
        self.data["facts"][0]["origin"] = "inferred"
        self.invalid()

    def test_path_rejected(self):
        self.data["assets"][0]["path"] = "not_allowed"
        self.invalid()

    def test_pilot_totals(self):
        pilot = load("pilot.json")
        trials = pilot["media_trials"]
        total = pilot["media_totals"]
        for k in ("frames", "windows", "original_bytes"):
            self.assertEqual(sum(t[k] for t in trials), total[k])
        self.assertAlmostEqual(sum(t["sec"] for t in trials), total["sec"])
        for k in ("640", "960", "grid3", "grid4"):
            b = sum(t[k]["bytes"] for t in trials)
            self.assertEqual(b, total[k]["total_bytes"])
            self.assertEqual(round(b*60/total["sec"]/1e6, 4), total[k]["mb_min"])
        for t in trials:
            for k in ("640", "960"):
                self.assertEqual(t[k]["frames"], t["frames"])
                self.assertLessEqual(t[k]["max_pts_error_ms"], 0.01)
        self.assertEqual(sum(pilot["inventory"]["group_sizes"]), pilot["core_roundtrip"]["versions"])
        self.assertEqual(pilot["inventory"]["metrics"]["mp4"]["total"], pilot["core_roundtrip"]["outputs"])


if __name__ == "__main__":
    unittest.main()
