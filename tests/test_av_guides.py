"""Exercise the optional, structured guides without the study collection or a running Studio."""
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from decimal import Decimal
from itertools import accumulate
import io
import json
from pathlib import Path
import re
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from defusedxml import ElementTree
import pymupdf

from motionforge import __main__ as cli, workspace
from motionforge.agent_output import compact
from motionforge.studio import mcp_server
from motionforge.studio.cut_edits import compile_edits, select
from motionforge.studio.state import apply_patch
from tests.test_workbench import coast

ROOT = Path(__file__).resolve().parents[1]
BOOKS = ("av", "av-edit", "av-visual", "av-sound", "av-cases")
CASES = [f"R{i:03}" for i in range(1, 82)]


def unique(pairs):
    keys = dict(pairs)
    if len(keys) != len(pairs):
        raise ValueError("duplicate JSON key")
    return keys


class AVGuides(TestCase):
    @classmethod
    def setUpClass(cls):
        # Simulate a text-only repository update. No footage, illustrations or audio.
        scratch = ROOT / "outputs"
        scratch.mkdir(exist_ok=True)
        cls.root = Path(cls.enterClassContext(TemporaryDirectory(dir=scratch))).resolve()
        cls.guides = cls.root / "knowledge/guides"
        cls.guides.mkdir(parents=True)
        copyfile(ROOT / "AGENT-WORKFLOWS.md", cls.root / "AGENT-WORKFLOWS.md")
        cls.records = {}
        for name in (*BOOKS, "av-camera"):
            rel = Path("knowledge/guides") / f"{name}.guide.json"
            copyfile(ROOT / rel, cls.root / rel)
            cls.records[name] = json.loads((cls.root / rel).read_text(encoding="utf-8"), object_pairs_hook=unique)
        cls.enterClassContext(patch.object(workspace, "ROOT", cls.root))

    def test_discovery_order_and_complete_single_record(self):
        core = workspace.inspect("guides", path="core")
        # Navigation must be visible on the first page even on installs with longer core rules.
        chunks, current = [core["data"]], core
        while "nextOffset" in current:
            current = workspace.inspect("guides", path="core", offset=current["nextOffset"])
            self.assertTrue(current["data"])
            chunks.append(current["data"])
        self.assertEqual("".join(chunks), workspace.guide("core"))
        self.assertIn("可跳过", core["data"])
        self.assertIn("fields=try,avoid,check", core["data"])
        self.assertTrue(set(BOOKS).issubset(workspace.guide("")))
        for name, records in self.records.items():
            self.assertIn("av/index", core["data"])
            if name != "av":
                self.assertIn(name+"/index", self.records["av"]["index"]["more"])
            names = [key for key in records if "/" not in key]
            self.assertEqual(workspace.guide(name), names)
            first = workspace.inspect("guides", path=name)
            self.assertEqual(first["data"], names[:8])
            self.assertEqual(first["nextOffset"], 8)
            self.assertEqual(workspace.inspect("guides", path=name, offset=8)["data"], names[8:16])
            for key, record in records.items():
                with self.subTest(book=name, key=key):
                    item = workspace.inspect("guides", path=f"{name}/{key}")
                    self.assertNotIn("nextOffset", item)
                    # Includes nested arrays. No field may be silently sampled or cut off.
                    self.assertEqual(item["data"], record)
                    self.assertLessEqual(len(compact(record)), 1600)
                    if key in names:
                        self.assertEqual(workspace.guide(f"{name}/{names.index(key)}"), record)
        for key in ("recut", "gesture", "reveal", "return", "pace", "detail"):
            self.assertIn(key, self.records["av-edit"])
        self.assertEqual([k for k in workspace.guide("av-cases") if k.startswith("R")], CASES)
        for invalid in ("av-cases/R000", "av-cases/R082", "av-cases/R007/missing",
                        "av-cases/../AGENTS.md", "../av-cases/R007", "dreamina-courtyard.json"):
            with self.assertRaises(ValueError):
                workspace.guide(invalid)

    def test_cli_mcp_projection_and_revalidation(self):
        for path, fields in (
            ("av-edit/brief", ["try", "avoid", "check"]),
            ("av-visual/crop", ["example"]),
            ("av-sound/opening", ["try", "check"]),
            ("av-cases/R007", ["sound", "heard_s"]),
            ("av-cases/R007/stats", ["mix80ms"]),
        ):
            with self.subTest(path=path), redirect_stdout(io.StringIO()) as out:
                args = ["workspace", "guides", "--path", path, "--fields", ",".join(fields)]
                self.assertEqual(cli.main(args), 0)
                result = json.loads(out.getvalue())
                request = dict(area="guides", path=path, fields=fields)
                self.assertEqual(mcp_server._call_tool("wsmotion_workspace", request), result)
                whole = workspace.guide(path)
                self.assertEqual(result["data"], {f:whole[f] for f in fields})
                self.assertLess(len(compact(result["data"])), len(compact(whole)))
                self.assertEqual(workspace.inspect(**request, since=result["cursor"]), {"unchanged":True})
                changed = workspace.inspect("guides", path=path, since=result["cursor"])
                self.assertEqual(changed["data"], whole)

    def test_decisions_separate_observations_from_actions(self):
        for name in BOOKS[:-1]:
            records = self.records[name]
            index = records["index"]
            self.assertEqual(index["base"], name+"/")
            topics = {k for k in records if k not in ("meta", "index", "quick") and "/" not in k}
            self.assertEqual(Counter(key for label,group in index.items() if isinstance(group,dict) and label!="use" for key in group),
                             Counter(topics))
            for topic in topics:
                with self.subTest(book=name, topic=topic):
                    row = records[topic]
                    # Bound the actual UTF-8 payload across writing systems.
                    self.assertLessEqual(len(compact(row).encode("utf-8")), 1152)
                    self.assertTrue(all(row[k] for k in ("when","obs","try","avoid","check")))
                    self.assertIsInstance(row["try"], list)
                    self.assertGreaterEqual(len(row["obs"]), 2)
                    self.assertTrue(row["obs"].keys() <= set(CASES))
                    for route in row.get("see", []):
                        self.assertTrue(workspace.guide(route))
            self.assertTrue(records["meta"]["optional"])

    def test_workbench_routes_are_optional_selective_and_connected(self):
        index = self.records["av"]["index"]
        quick = workspace.guide("av/quick")
        self.assertEqual(index["quick"], list(quick))
        fields = ["frame", "audio", "grade"]
        subset = workspace.inspect("guides", path="av/quick", fields=fields)
        self.assertEqual(subset["data"], {k:quick[k] for k in fields})
        self.assertLess(len(compact(subset)), 550)
        use = index["use"]
        tasks = use["plan"] + use["make"] + use["finish"]
        self.assertEqual(len(set(tasks)), len(tasks))
        self.assertEqual(set(tasks), {k.split("/")[1] for k in self.records["av"] if k.startswith("use/")})
        fields = ["try", "avoid", "check"]
        for name in tasks:
            with self.subTest(task=name):
                path = use["base"] + name
                card = workspace.guide(path)
                request = dict(area="guides", path=path, fields=fields)
                got = mcp_server._call_tool("wsmotion_workspace", request)
                self.assertEqual(got["data"], {k:card[k] for k in fields})
                self.assertNotIn("nextOffset", got)
                self.assertTrue(all(got["data"].values()))
                self.assertLess(len(compact(got["data"]).encode("utf-8")), 720)
                self.assertTrue(card["see"])
                for ref in card["see"]:
                    self.assertIn("obs", workspace.guide(ref))
        for ref in index["examples"]:
            row = workspace.guide(ref)
            self.assertTrue(row["check"])
            self.assertTrue(row["given"])
        self.assertEqual(len(workspace.guide("av/count/example")["sound"]), 3)
        self.assertEqual(len(workspace.guide("av/proof/example")["picture"]), 3)
        self.assertNotIn("stats", compact(workspace.guide("av/use/grade")))

    def test_case_routes_and_english_enums(self):
        cases = self.records["av-cases"]
        lookup = cases["audio"]["lookup"]
        info = workspace.inspect("guides", path=lookup["path"], fields=lookup["fields"])
        self.assertEqual(set(info["data"]), {"mix80ms"})
        self.assertEqual(info["data"]["mix80ms"]["cutNearHit"], [3, 25])
        for field in cases["R007/stats"]:
            self.assertIn(field, cases["read"]["stats"])
        for section in cases["index"]["keys"]:
            self.assertIn(section, cases)
        for topic in ("edit", "sound"):
            for ids in cases["index"][topic].values():
                self.assertTrue(ids and set(ids) <= set(CASES))
        for key in CASES:
            self.assertNotIn("type", cases[key])
            self.assertIn(cases[key]["view"], ("landscape", "portrait"))
        labels = [ids.split() for area in ("visual", "edit", "sound")
                  for ids in cases["find"][area].values()]
        self.assertTrue(all(ids and set(ids) <= set(CASES) for ids in labels))
        self.assertTrue(any(n > 1 for n in Counter(k for ids in labels for k in ids).values()))
        for book in BOOKS:
            self.assertEqual(self.records[book]["meta"]["entry"], book + "/index")
            self.assertTrue(self.records[book]["meta"]["optional"])

    def test_optional_diagrams_and_no_private_dependencies(self):
        private = re.compile(r"(?i)[a-z]:[\\/]|(?:https?|file)://|\\\\|(?:outputs|tasks)[\\/]|"
                             r"\.(?:mp4|mov|mkv|wav|aac|mp3|m4a|jpg|jpeg|npz|npy|txt)\b")
        suffix = re.compile(r"(?<![A-Za-z0-9_])(?=[a-z0-9]{6}(?![A-Za-z0-9_]))"
                            r"(?=[a-z0-9]*[a-z])(?=[a-z0-9]*\d)[a-z0-9]{6}")
        for book, records in self.records.items():
            text = compact(records)
            self.assertFalse(private.search(text) or suffix.search(text), book)
        for key in ("axis","crop"):
            decision = workspace.guide("av-visual/"+key)
            self.assertTrue(decision["example"])
            self.assertNotIn(".svg", compact(decision))
            ref = workspace.guide(f"av-visual/{key}/diagram")
            self.assertFalse(ref["required"])
            self.assertEqual(ref["file"], f"knowledge/av/{key}.svg")
            self.assertFalse((self.root / ref["file"]).exists())
            file = ROOT / ref["file"]
            svg = ElementTree.parse(file).getroot()
            self.assertTrue(svg.findtext("{*}desc"))
            for elem in svg.iter():
                self.assertNotIn(elem.tag.split("}")[-1], ("image", "script", "foreignObject"))
                for attr, value in elem.attrib.items():
                    if attr.endswith("href"):
                        self.assertTrue(value.startswith("#"))
                        self.assertIsNotNone(svg.find(f".//*[@id='{value[1:]}']"))
            with pymupdf.open(file) as doc:
                pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(.25,.25))
                self.assertGreater(len(set(pix.samples)), 32)

    def test_81_cases_stats_and_sequences(self):
        records = self.records["av-cases"]
        groups = defaultdict(list)
        density = defaultdict(Counter)
        shots = 0
        for key in CASES:
            with self.subTest(key=key):
                card = records[key]
                self.assertTrue(all(card[field] for field in ("visual","edit","sound","heard_s")))
                self.assertFalse({"seq","mix80ms","stats"}.intersection(card))
                for path in card.get("see", []):
                    self.assertIn(key, workspace.guide(path)["obs"])
                stats = records[key+"/stats"]
                group = card["set"]
                start, end = [Decimal(str(v)) for v in stats["body_s"]]
                duration = Decimal(str(stats["full_s"]))
                self.assertTrue(0 <= start < end <= duration)
                last = Decimal("-1")
                for span in card["heard_s"].split(","):
                    a,b = map(Decimal, span.split("-"))
                    self.assertTrue(last < a < b <= duration and a >= 0)
                    last = b
                origin, data = records[key+"/seq"].split("|")
                seq = data.split()
                self.assertTrue(all(re.fullmatch(r"[SPFADG][1-9]\d*", part) for part in seq))
                lengths = [int(part[1:]) for part in seq]
                self.assertEqual(int(origin), start*100)
                self.assertEqual(len(lengths), stats["shots"])
                self.assertEqual(sum(lengths), (end-start)*100)
                self.assertEqual(median(lengths)/100, stats["median_s"])
                shots += len(lengths)
                marks = list(accumulate(lengths, initial=int(origin)))
                first, stop = [Decimal(str(t))*100 for t in stats["dense4_s"]]
                self.assertEqual(marks.index(stop) - marks.index(first), 4)
                # Rounding both endpoints can move a tie by up to two centiseconds.
                self.assertLessEqual(stop-first-min(b-a for a,b in zip(marks, marks[4:])), 2)
                third = int(3*(first+stop-2*marks[0])/(2*sum(lengths)))
                density[group][third] += 1
                low,mid,high,chroma = stats["Y10_50_90_C"]
                self.assertTrue(0 <= low <= mid <= high <= 255 and 0 <= chroma <= 255)
                mix = stats["mix80ms"]
                a,b = mix["cutNearHit"]
                c,d = mix["shift"]
                e,f = mix["hitNearCut"]
                self.assertTrue(0 <= a <= b < len(seq) and b > 0)
                self.assertTrue(0 <= c <= d == 120*b and 0 <= e <= f and f > 0)
                groups[group].append((a/b, c/d, a/b-c/d, e/f))
        self.assertEqual(shots, 3987)
        self.assertEqual({g:len(v) for g,v in groups.items()}, {"dev":59, "check":17, "linked":5})
        groups["all"] = [row for items in groups.values() for row in items]
        density["all"] = sum(density.values(), Counter())
        for name, rows in groups.items():
            self.assertEqual(records["pace"][name][2], [density[name][i] for i in range(3)])
            rates = [round(100*median(col),2) for col in zip(*rows)]
            self.assertEqual(records["sync"][name], rates+[sum(row[2]>0 for row in rows),len(rows)])

    def test_skip_guides_and_keep_technical_validation(self):
        project = coast()
        with patch.object(workspace, "guide", side_effect=AssertionError("optional knowledge")):
            for cut in (2,10):
                edits = [dict(op="roll", target="layer:a", at=cut),
                         dict(op="set", target="audio:sfx", values=dict(enabled=False))]
                doc, operations, _, _ = compile_edits(project, edits)
                self.assertEqual(apply_patch(project, operations), doc)
                self.assertEqual(select(doc, "layer:a")[0]["end"], cut)
                self.assertEqual(select(doc, "layer:b")[0]["start"], cut)
                self.assertFalse(select(doc, "audio:sfx")[0]["item"]["enabled"])
                self.assertEqual(doc["meta"]["duration"], 12)
            with self.assertRaises(ValueError):
                compile_edits(project, [dict(op="roll", target="layer:a", at=13)])
