"""Real WebGL2/FFmpeg integration test using an isolated Studio and browser profile."""
import base64
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
from pathlib import Path

import av
import numpy as np
import uvicorn
from websockets.sync.client import connect

from motionforge.ae.spec2ae import Compiler
from motionforge.__main__ import validate_project
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Project
from motionforge.studio.server import create_app
from scripts.test_studio_animation import BROWSER, ROOT


def triangle_glb():
    vertices = struct.pack("<9f", -1, -.5, 0, 1, -.5, 0, 0, 1, 0)
    scene = dict(asset={"version":"2.0"}, scene=0, scenes=[{"nodes":[0]}], nodes=[{"mesh":0}],
                 meshes=[{"primitives":[{"attributes":{"POSITION":0}}]}],
                 buffers=[{"byteLength":len(vertices)}], bufferViews=[{"buffer":0,"byteLength":len(vertices)}],
                 accessors=[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3",
                             "min":[-1,-.5,0],"max":[1,1,0]}])
    data = json.dumps(scene).encode("utf-8")
    data += b" " * (-len(data) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28+len(data)+len(vertices), len(data), b"JSON")
            + data + struct.pack("<I4s",len(vertices),b"BIN\0") + vertices)


@unittest.skipUnless(BROWSER, "Local Chromium required")
class TestThreeStudio(unittest.TestCase):
    def setUp(self):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        root = self.root = Path(directory.name)
        self.spec = root/"demo/project/spec.json"
        self.spec.parent.mkdir(parents=True)
        size = dict(width=2560, height=1440)
        self.spec.write_text(json.dumps(dict(schemaVersion="1.0",
            meta=dict(designCanvas=size, renderCanvas=size, fps=8, duration=1),
            compositions=dict(main=dict(**size, duration=1, layers=[])))), encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = create_app(self.spec, tasks=root)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (setattr(server, "should_exit", True), thread.join(10)))
        self.wait(lambda: server.started)
        profile = root / "profile"
        browser = subprocess.Popen([BROWSER, "--headless", "--disable-background-networking",
            "--no-first-run", "--no-default-browser-check", "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader", "--remote-debugging-port=0", "--window-size=1440,900",
            f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "TEMP": str(root), "TMP": str(root)})
        self.addCleanup(lambda: (browser.kill(), browser.wait(timeout=10)))
        devtools = profile / "DevToolsActivePort"
        self.wait(lambda: devtools.is_file() and devtools.stat().st_size)
        debug_port = int(devtools.read_text(encoding="utf-8").splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=5) as response:
            page = next(p for p in json.loads(response.read().decode("utf-8")) if p["type"] == "page")
        self.ws = self.enterContext(connect(page["webSocketDebuggerUrl"], max_size=10<<20, proxy=None))
        self.addCleanup(lambda: self.call("Browser.close"))
        self.seq = 0
        self.call("Runtime.enable")
        self.call("Page.navigate", url=f"http://127.0.0.1:{port}/3d?project=demo")
        self.wait(lambda: self.js("document.querySelector('#bake')?.disabled===false || document.querySelector('[data-error=true]')!==null"))
        self.assertFalse(self.js("document.querySelector('#bake').disabled"),self.status())

    def call(self, method, **params):
        self.seq += 1
        self.ws.send(json.dumps(dict(id=self.seq, method=method, params=params)))
        while True:
            msg = json.loads(self.ws.recv(timeout=40))
            if msg.get("id") == self.seq:
                return msg["result"]
            if msg.get("method") == "Runtime.exceptionThrown":
                raise AssertionError(str(msg)[:900])

    def js(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise AssertionError(str(result["exceptionDetails"])[:1000])
        return result["result"].get("value")

    def wait(self, predicate):
        end = time.monotonic()+60
        while not predicate():
            if time.monotonic()>end:
                self.fail("Timeout: "+(self.status() if hasattr(self,"ws") else "startup"))
            time.sleep(.08)

    def status(self):
        return self.js("document.getElementById('status')?.textContent") or ""

    def bake(self):
        self.js("document.getElementById('bake').click()")
        self.wait(lambda: self.js("!document.getElementById('bake').disabled"))
        print(self.status())
        self.assertIn("已入轨", self.status())

    def test_unsupported_gpu(self):
        with patch("motionforge.export.dlss5._runtime", return_value=("worker","dll","driver","test")), \
                patch("motionforge.export.dlss5._probe", return_value="显卡不支持 DLSS 5"):
            self.js("document.documentElement.dataset.oldPage='1'")
            self.call("Page.reload",ignoreCache=True)
            self.wait(lambda: self.js("!document.documentElement.dataset.oldPage && document.querySelector('#dlss5')?.dataset.ready"))
            self.assertTrue(self.js("document.querySelector('#dlss5').disabled"))
            self.assertIn("显卡不支持",self.js("document.querySelector('#dlss5-info').textContent"))
            self.js("document.querySelector('#dlss5').click()")
            self.assertFalse(self.js("document.querySelector('#dlss5').checked"))
            self.js("document.querySelector('#duration').value=.25;document.querySelector('#duration').dispatchEvent(new Event('change'))")
            self.bake()
            self.assertIn("已跳过 DLSS 5",self.status())
            saved = Project.model_validate_json(self.spec.read_text(encoding="utf-8"))
            self.assertTrue(next(iter(saved.scenes3d.values())).dlss5)
            self.assertTrue(validate_project(self.spec)["valid"])

    def test_end_to_end(self):
        self.wait(lambda: self.js("document.querySelector('#dlss5').dataset.ready"))
        supported = not self.js("document.querySelector('#dlss5').disabled")
        self.assertEqual(self.js("document.querySelector('#dlss5').checked"), supported)
        time.sleep(.5)
        screenshot = self.call("Page.captureScreenshot", format="png")
        (ROOT/"tasks/_cache/three-studio.png").write_bytes(base64.b64decode(screenshot["data"]))
        self.js("document.querySelector('#key').click();document.querySelector('#next').click();document.querySelector('#key').click()")
        self.bake()
        p = Project.model_validate_json(self.spec.read_text(encoding="utf-8"))
        self.assertEqual(len(next(iter(p.scenes3d.values())).objects[0].keys),2)
        layer, = p.compositions["main"].layers
        path = self.spec.parent / p.assets[layer.assetId].src
        stamp = path.stat().st_mtime_ns
        with av.open(str(path)) as clip:
            frames = [frame.to_ndarray(format="rgba") for frame in clip.decode(video=0)]
        self.assertEqual(len(frames),8)
        alpha = frames[0][:,:,3]
        self.assertEqual(alpha[0,0],0)
        self.assertGreater(np.count_nonzero(alpha>240),2000)
        self.assertGreater(np.count_nonzero((alpha>8)&(alpha<248)),20)
        self.assertGreater(np.mean(np.abs(frames[0].astype(float)-frames[-1])),2)
        with Renderer(p,self.spec.parent) as r:
            self.assertNotEqual(bytes(r.rgba(0,alpha=True)),bytes(r.rgba(.75,alpha=True)))
        c = Compiler(p,self.spec.parent,self.root/"ae")
        manifest = c.compile()
        main = next(item for item in manifest["comps"] if item["cid"] == "main")
        entry = json.loads((c.output/main["file"]).read_text(encoding="utf-8"))["layers"][0]
        self.assertEqual(entry["t"],"video")
        self.assertTrue(entry["straightAlpha"])
        self.assertEqual(manifest["cameraSync"],1)
        snapshot = c.output/entry["cameraSync"]
        self.assertEqual(snapshot.read_bytes(),(self.spec.parent/p.assets[layer.assetId].cameraSync).read_bytes())
        samples = json.loads(snapshot.read_text(encoding="utf-8"))["samples"]
        self.assertEqual([s["frame"] for s in samples],list(range(8)))
        self.assertEqual(samples[0]["data"]["points"][0]["id"],next(iter(p.scenes3d.values())).objects[0].anchorId)
        self.assertEqual((c.output/entry["src"]).read_bytes(),path.read_bytes())
        self.bake()
        self.assertIn("缓存命中", self.status())
        self.assertEqual(path.stat().st_mtime_ns,stamp)
        if supported:
            self.js("document.querySelector('#dlss5').click()")
            self.bake()
            self.assertIn("DLSS 5 已关闭", self.status())
            bypass = Project.model_validate_json(self.spec.read_text(encoding="utf-8"))
            self.assertFalse(next(iter(bypass.scenes3d.values())).dlss5)
            self.js("document.querySelector('#dlss5').click()")
            self.bake()
            self.assertIn("缓存命中", self.status())
            self.assertEqual(path.stat().st_mtime_ns, stamp)
        self.js("document.querySelector('#add').click()")
        self.bake()
        p = Project.model_validate_json(self.spec.read_text(encoding="utf-8"))
        updated, = p.compositions["main"].layers
        self.assertEqual(updated.id,layer.id)
        self.assertNotEqual(updated.assetId,layer.assetId)
        self.js("document.querySelector('#back').click()")
        self.wait(lambda: self.js("!!document.querySelector('#reference-link')?.href.includes('project=demo')"))
        self.assertFalse(self.js("!!document.querySelector('#three-link')"))

    def test_glb_and_camera(self):
        path = self.root / "example.glb"
        path.write_bytes(triangle_glb())
        self.js("document.querySelector('[data-preset=empty]').click()")
        self.wait(lambda: self.js("document.querySelector('#objects').childElementCount===0"))
        root = self.call("DOM.getDocument")["root"]["nodeId"]
        field = self.call("DOM.querySelector",nodeId=root,selector="#file")["nodeId"]
        self.call("DOM.setFileInputFiles",nodeId=field,files=[str(path)])
        self.wait(lambda: self.js("document.querySelector('#objects').childElementCount===1"))
        self.js("""const channel=document.querySelector('#channel');
          channel.value="camera"; channel.dispatchEvent(new Event('change'));
          document.querySelector('#key').click();
          document.querySelector('#next').click();
          document.querySelector('#view').dispatchEvent(new WheelEvent('wheel',{deltaY:150}));
          document.querySelector('#duration').value=.25;
          document.querySelector('#duration').dispatchEvent(new Event('change'))""")
        self.bake()
        self.assertTrue(validate_project(self.spec)["valid"])
        p = Project.model_validate_json(self.spec.read_text(encoding="utf-8"))
        scene, = p.scenes3d.values()
        self.assertEqual(scene.objects[0].kind,"glb")
        self.assertEqual(len(scene.camera.keys),2)
        asset, = p.assets.values()
        with av.open(str(self.spec.parent/asset.src)) as clip:
            masks = [frame.to_ndarray(format="rgba")[:,:,3] > 240 for frame in clip.decode(video=0)]
        self.assertEqual(len(masks),2)
        self.assertGreater(masks[0].sum(),masks[1].sum())
        self.assertGreater(masks[1].sum(),1000)
        # Don't let the old DOM satisfy the post-reload readiness check.
        self.js("document.documentElement.dataset.oldPage='1'")
        self.call("Page.reload",ignoreCache=True)
        self.wait(lambda: self.js("!document.documentElement.dataset.oldPage && document.querySelector('#bake')?.disabled===false"))
        self.wait(lambda: self.js("document.querySelector('#objects')?.textContent.includes('example.glb')"))
        self.bake()
        self.assertIn("缓存命中",self.status())
