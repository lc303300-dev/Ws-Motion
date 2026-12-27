import json
import tempfile
import unittest
from pathlib import Path

from motionforge.importers.dreamina_refs import bind_images, prepare_args


class DreaminaRefs(unittest.TestCase):
    def setUp(self):
        self.job = dict(prompt="＠金凤 展翼，@金凤 剪影 映出 @金凤。",
                        refs=[dict(assetId="a",label="金凤 剪影"), dict(assetId="b",label="金凤")])
        self.nodes = dict(b="node_02",a="node_01")

    def test_inline_mentions_follow_identity_not_position(self):
        args = bind_images(self.job, self.nodes)
        self.assertEqual(args, ["--prompt","{{node:node_02}} 展翼，{{node:node_01}} 映出 {{node:node_02}}。",
                                "--ref","node:node_01","--ref","node:node_02"])

    def test_bad_bindings(self):
        for nodes in ({"a":"node_01"}, dict(a="node_01",b="node_01"), dict(a="node_01",b="other")):
            self.assertRaises(ValueError, bind_images, self.job, nodes)
        for text in ("图一图二", "@金凤", "@金凤 @金凤 剪影 @未知", "{{node:node_01}}"):
            self.assertRaises(ValueError, bind_images, dict(self.job,prompt=text), self.nodes)

    def test_preflight_matches_create(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            files = []
            for name,obj in (("job",self.job),("nodes",self.nodes)):
                path = Path(tmp) / (name+".json")
                path.write_text(json.dumps(obj,ensure_ascii=False),encoding="utf-8")
                files.append(str(path))
            args = prepare_args(["bind-prompt",*files])
            create = ["node","create","video","--mode","m2v"]
            self.assertEqual(prepare_args([*create,"--story-job",*files]),create+args)
            self.assertRaises(ValueError,prepare_args,[*create,"--story-job",*files,"--ref","node:node_03"])
            self.assertEqual(prepare_args(["auth","status"]),["auth","status"])
