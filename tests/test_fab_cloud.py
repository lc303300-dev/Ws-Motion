"""Offline coverage for the optional Fab-only transport."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from motionforge.blender import fab, fab_cloud as cloud

UID = "00000000-0000-0000-0000-000000000001"
FILE = "00000000-0000-0000-0000-000000000002"
URL = "https://example.epicgamescdn.com/file.zip?signature=private"
ROW = dict(uid=UID,title="Sandstone",user=dict(uid=cloud.SELLER))


class FabCloudTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(fab,"CACHE",self.root))
        self.owned = True
        self.requested = []
        self.file = dict(uid=FILE,name="texture_2k.zip",fileSize=333)

    def get(self,path):
        self.requested.append(path)
        if "/search?" in path:
            return dict(results=[ROW, dict(user=dict(uid="other"))],cursors=dict(next="next="))
        state = dict(uid=UID,acquired=self.owned,entitlementId="private")
        if "listing_ids=" in path:
            return [state]
        if "/listings-states/" in path:
            return state
        if path.endswith("asset-formats"):
            return [dict(assetFormatType=dict(code="texture-set"),files=[self.file])]
        if path.endswith("download-info"):
            return dict(downloadInfo=[dict(type="binary",downloadUrl=URL)])
        return ROW

    def test_filter(self):
        data = cloud.search(self.get,"砂岩",10,"a&b")
        self.assertIn("q=sandstone", self.requested[0])
        self.assertIn("cursor=a%26b",self.requested[0])
        self.assertTrue(data["results"][0]["owned"])
        self.assertEqual(len(data["results"]),1)
        self.assertNotIn("private",json.dumps(data))
        self.assertEqual(data["nextCursor"],"next=")

    def test_reject_without_download(self):
        self.owned = False
        with self.assertRaisesRegex(ValueError,"持有"):
            cloud.download_plan(self.get,UID,FILE,500)
        self.assertFalse(any(p.endswith("asset-formats") for p in self.requested))
        self.owned = True
        with self.assertRaisesRegex(ValueError,"限额"):
            cloud.download_plan(self.get,UID,FILE,30)
        with self.assertRaises(ValueError):
            cloud.download_plan(self.get,UID,UID,500)
        with self.assertRaises(ValueError):
            cloud.download_plan(self.get,UID,None,500,"texture-set","raw")
        self.assertFalse(any("download-info" in p for p in self.requested))

    def test_zip_and_cache(self):
        raw = io.BytesIO()
        with ZipFile(raw,"w") as z:
            z.writestr("assets/Rock_2K_BaseColor.jpg",b"data")
            z.writestr("ignore.exe",b"ignored")
        self.file["fileSize"] = len(raw.getvalue())
        from types import SimpleNamespace
        args = SimpleNamespace(operation="fetch",query=UID,file_id=None,format="texture-set",
                               quality="mid",max_mib=2)
        with patch.object(cloud.fab_session,"run",lambda fn:fn(self.get)), patch.object(cloud,"build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(raw.getvalue())
            first = cloud.command(args,[])
            second = cloud.command(args,[self.root/"downloads"])
            self.assertFalse(first["reused"])
            self.assertTrue(second["reused"])
            self.assertEqual(second["packages"],[UID+"/texture-set/mid"])
            self.assertEqual(opener.return_value.open.call_count,1)
            self.assertFalse(list(self.root.rglob("*.exe")))
            self.assertNotIn("private",(self.root/"index.json").read_text(encoding="utf-8"))
            self.assertNotIn("private",next(self.root.rglob("metadata")).read_text(encoding="utf-8"))
            self.owned = False
            with self.assertRaises(ValueError):
                cloud.command(args,[self.root/"downloads"])

    def test_untrusted_archive(self):
        for name in ("../out.txt","a/../../out.txt","C:/out.txt","/out.txt"):
            archive = self.root/"download.zip"
            with ZipFile(archive,"w") as z:
                z.writestr(name,b"payload")
            with self.assertRaises(ValueError):
                cloud.unpack(archive,self.root,100)
        for url in ("https://fakeepicgamescdn.com/file","http://cdn.fab.com/z","https://cdn.fab.com@other.com/x"):
            self.assertFalse(cloud.valid_cdn(url))

    def test_zip_limits_and_error_privacy(self):
        archive = self.root/"file.zip"
        with ZipFile(archive,"w") as z:
            z.writestr("good.txt",b"12345")
        with self.assertRaises(ValueError):
            cloud.unpack(archive,self.root,4)
        with patch.object(cloud,"build_opener",side_effect=OSError(URL)):
            with self.assertRaises(ValueError) as caught:
                cloud.transfer(URL,self.root/"download",100)
        self.assertNotIn("private",str(caught.exception))
