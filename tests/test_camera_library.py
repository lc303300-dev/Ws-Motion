"""Portable camera evidence, selective reads and local on-demand comparison."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import av

from motionforge import workspace
from motionforge.agent_output import compact
from motionforge.core import camera_library as lib
from motionforge.experience import load
from motionforge.experience_camera import PAGE, checked_path, verify_camera
from motionforge.studio import cut_agent, mcp_server
from tests.test_camera_analysis import video

ROOT = Path(__file__).resolve().parents[1]


class TestCameraLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book = lib._book()
        cls.cases = load(ROOT / "knowledge/guides/av-cases.guide.json")
        cls.first = {f"R{i:03}" for i in range(1,82)}

    def test_every_shot_and_exemplar_addresses_the_same_film(self):
        check = verify_camera(self.book,self.cases,self.first)
        self.assertEqual(check,{"cases":81,"moves":192,"shots":3987})
        self.assertEqual(check,workspace.inspect("experience",path="verify")["camera"])
        self.assertEqual(sum(self.book[r]["unknown"] for r in self.first),29)
        self.assertEqual(sum(self.book[r]["complete"] for r in self.first),3120)
        count = 0
        with patch.object(lib,"_book",return_value=self.book), patch.object(av,"open",side_effect=AssertionError):
            for rid in sorted(self.first):
                row = self.book[rid]
                self.assertLessEqual(len(compact(row).encode()),1600)
                self.assertTrue(any(m["basis"]=="scene" for m in row["moves"]))
                self.assertGreaterEqual(len(row["moves"]),2)
                for i,item in enumerate(row["moves"],1):
                    sample = lib.exemplar(rid,i)
                    self.assertTrue(sample["basis"] in ("scene","subject","layered"))
                    self.assertTrue(sample["evidence"]["cross"] in ("strong","partial"))
                    self.assertEqual(sample["origin"],"portableCase")
                    self.assertEqual(item["seen"],sample["seen"])
                    self.assertEqual(len(sample["curve"]),9)
                    self.assertNotIn("samples",sample)
                    self.assertNotIn("geometry",sample)
                    self.assertNotIn("clock",sample)
                    self.assertEqual("limitedBackground" in sample["flags"],sample["basis"]!="scene")
                    count+=1
        self.assertEqual(count,check["moves"])

    def test_sensitivity_survives_distribution_and_does_not_vote_for_a_direction(self):
        paths = [v for k,v in self.book.items() if k.startswith("R") and k.count("/")==1]
        self.assertEqual(sum("variableAxes" in p["evidence"] for p in paths),23)
        self.assertEqual(sum("variablePhase" in p["evidence"] for p in paths),22)
        self.assertTrue(all(p["phase"][1] is None for p in paths if "variablePhase" in p["evidence"]))
        test = lib.exemplar("R035",3)
        self.assertIn("axisSensitive",test["flags"])
        self.assertIsNotNone(test["phase"][2])
        onset = lib.exemplar("R002",3)["phase"][0]
        self.assertGreater(onset,0)
        candidate = copy.deepcopy(self.book)
        candidate["R035/3"]["evidence"]["variableAxes"] = list(test["axes"])
        with patch.object(lib,"_book",return_value=candidate):
            hits = [(x["case"],x["move"]) for x in lib.matches(test,3)]
        self.assertNotIn(("R035",3),hits)

    def test_changed_or_damaged_paths_fail_closed(self):
        rid = "R003"
        for field,bad in (("curve",[[0.]*4]*7),("aspect",0),("overlap",2),("duration",True),
                          ("flags",["wrong"]),("phase",[.9,.3,.7]),("axes",["forward"])):
            obj = {**self.book, rid+"/1":{**self.book[rid+"/1"],field:bad}}
            with self.subTest(field=field),self.assertRaises(ValueError):
                checked_path(obj,rid,1)
        for case,move in (("R080",True), ("R080",0), ("R000",1), ("R999",1), ("R003",4),
                          ("R081/1",1),("../../../source",1)):
            with self.assertRaises(ValueError):
                lib.exemplar(case,move)
        broken = copy.deepcopy(self.book)
        broken[rid+"/flow/1"]["motion"].pop()
        with self.assertRaises(ValueError):
            verify_camera(broken,self.cases,self.first)

    def test_optional_shortcuts_and_field_selection(self):
        labels = {"镜头平移":"pass", "镜头停稳":"timing", "运镜怎么跟拍":"follow",
                  "复合运镜":"blend", "主体锁定":"follow", "locked off":"hold", "环绕运镜":"arc",
                  "推镜头或变焦":"scale", "camera orbit":"arc", "camera motion":"blend"}
        with patch.object(av,"open",side_effect=AssertionError("no reference access")), \
                patch("motionforge.workspace.read_spec",side_effect=AssertionError("no project")):
            for query,decision in labels.items():
                with self.subTest(query=query):
                    r=workspace.inspect("experience",query=query,fields=["check","tools"])
                    self.assertEqual(r["id"],"av-camera/"+decision)
                    self.assertIn("cameraMotion",r["data"]["tools"]["cut"])
                    self.assertNotIn("moves",r["data"])
                    self.assertLess(len(compact(r).encode()),900)
            for route,fields in (("R003",["moves"]), ("R003/1",["curve","phase"]),
                                 ("R003/flow/1",["first","motion"])):
                args=dict(area="experience",path="av-camera/"+route,fields=fields)
                r=mcp_server._call_tool("wsmotion_workspace",args)
                self.assertEqual(r,workspace.inspect(**args))
                self.assertEqual(list(r["data"]),fields)
                self.assertEqual(workspace.inspect(**args,since=r["cursor"]),{"unchanged":True})
                self.assertLess(len(compact(r).encode()),1700)
            self.assertLessEqual(len(r["data"]["motion"]),PAGE)
            with self.assertRaises(ValueError):
                workspace.inspect("experience",path="av-camera/R003",fields=["curve"])

    def test_find_examples_by_path_without_recommending_a_subject_as_an_orbit(self):
        sample=lib.exemplar("R003",1)
        rows=lib.matches(sample,3)
        self.assertEqual((rows[0]["case"],rows[0]["move"]),("R003",1))
        self.assertTrue(1<=len(rows)<=3)
        self.assertEqual(len(rows),len({m["case"] for m in rows}))
        self.assertTrue(all(m["basis"] in ("scene","layered") for m in rows))
        self.assertEqual(rows[0]["delta"],[0,0,0,0])
        self.assertEqual(rows[0]["durationRatio"],1)
        self.assertNotIn("score",rows[0])
        for k in ("driftOrLayers","subjectLost"):
            self.assertEqual(lib.matches(dict(sample,flags=[k]),3),[])
        self.assertEqual(lib.matches(dict(status="inconclusive"),3),[])
        self.assertEqual(lib.matches(dict(sample,axes=[],travel=2),3),[])

    def test_offline_mcp_comparison_and_retrieval(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT/"tests"))).resolve()
        path=root/"spec.json"
        canvas=dict(width=240,height=144)
        data=dict(schemaVersion="1.0",meta=dict(designCanvas=canvas,renderCanvas=canvas,duration=2,fps=25),
                  assets={"shot":dict(type="video",src="take.mkv")},
                  compositions=dict(main=dict(**canvas,duration=2,layers=[dict(id="v",type="video",assetId="shot")])))
        video(root/"take.mkv")
        path.write_text(json.dumps(data),encoding="utf8")
        snap=path.read_bytes()
        opts={"reference":dict(timeline=True,start=0,end=1.2),"target":{"case":"R003","move":1}}
        with patch("motionforge.__main__.resolve_studio_target",return_value=(path,"review",root)), \
                patch("motionforge.versions.Library",return_value=SimpleNamespace(trashed=set())), \
                patch("motionforge.versions.task_projects",return_value=[]):
            def run():
                return mcp_server._call_tool("wsmotion_cut",dict(project="review",
                           request=dict(action="cameraMotion",options=opts)))
            result=run()
            self.assertEqual(result["status"],"compared")
            self.assertEqual(result["target"]["basis"],"scene")
            self.assertNotIn("samples",result["reference"])
            self.assertIn("comparison",result)
            self.assertLess(len(compact(result).encode()),3200)
            opts["target"]={"match":2}
            result=run()
            self.assertEqual(result["status"],"measured")
            self.assertTrue(0<len(result["examples"])<=2)
            self.assertLess(len(compact(result).encode()),3000)
            self.assertNotIn(str(root),compact(result))
            opts.pop("target")
            with patch.object(lib,"_book",side_effect=AssertionError("no implicit retrieval")):
                self.assertEqual(run()["status"],"measured")
            with patch("motionforge.io.read_spec",side_effect=[data,dict(data,schemaVersion="1.1")]):
                with self.assertRaisesRegex(ValueError,"更新"):
                    run()
            with patch.object(av,"open",side_effect=AssertionError("reject invalid option first")):
                for invalid in ({"match":True},{"match":4},{"match":1,"case":"R003"},{"match":0}):
                    opts["target"]=invalid
                    with self.assertRaises(ValueError):
                        run()
        self.assertEqual(snap,path.read_bytes())
        self.assertIn("cameraMotion",cut_agent.ACTIONS)
