"""Optional UI regression. Run python -m unittest scripts.test_studio_animation."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BROWSER = (shutil.which("chromium") or shutil.which("google-chrome")
           or next((str(p) for p in (Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
                                     Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"))
                    if p.is_file()), None))
PAGE = """<!doctype html><body>waiting<script type="module">
import { Timeline } from "./timeline.js";
import { precisionReason } from "./gpu_player.js";
import { editedValue, transformAt, transformPatch } from "./inspector.js";
import { layerMatrix } from "./timeline_eval.js";
const remap = {k:[{t:0,v:1},{t:1,v:0}]};
function trim(entry){
  const ops = Timeline.prototype.clipOperations({kind:"trim",isTimedMedia:true,index:0,
    start:0,end:2,range:[.25,2],entry});
  return Object.fromEntries(ops.map(op=>[op.path.split("/").pop(),op.value]));
}
const cases = ["solid","precomp","shape"].map(type=>precisionReason({
  compositions:{main:{layers:[{type,trim:type==="shape"?{}:null,effects:[{type:"blur",radius:3}]}]}}}));
const anchor = {k:[{t:0,v:[0,0]},{t:1,v:[20,10]}]};
const layer={transform:{x:remap,anchor}};
document.body.textContent=JSON.stringify([trim({timeRemap:remap}),trim({playbackRate:-1}),
  trim({playbackRate:2}),cases.every(Boolean),transformAt(layer,.5).x,layerMatrix(layer,.5).slice(4),
  editedValue(remap,.5,4,.6).k[1],transformPatch(layer,0,.5,4,{anchor:[2,3]})[0].value.anchor.k[1]]);
</script>"""


@unittest.skipUnless(BROWSER, "Chrome/Chromium unavailable")
class StudioAnimation(unittest.TestCase):
    def run_page(self, page):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as temp:
            folder = Path(temp)
            site = folder / "web"
            shutil.copytree(ROOT / "motionforge/studio/web/js", site)
            (site / "index.html").write_text(page, encoding="utf-8")

            class Handler(SimpleHTTPRequestHandler):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, directory=str(site), **kwargs)

                def log_message(self, *args):
                    pass

            with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    result = subprocess.run([BROWSER, "--headless", "--disable-background-networking",
                        "--no-first-run", "--disable-gpu", f"--user-data-dir={folder / 'browser'}",
                        "--dump-dom", f"http://127.0.0.1:{server.server_port}/"], encoding="utf-8",
                        errors="replace", env={**os.environ, "TEMP": temp, "TMP": temp}, capture_output=True,
                        timeout=30, check=True)
                finally:
                    server.shutdown()
                    worker.join()
            body = result.stdout.split("<body>")[-1].split("</body>")[0]
            self.assertTrue(body.startswith("["), result.stderr[-1000:] + body[:100])
            return json.loads(body)

    def test_editor_modules(self):
        self.assertEqual(self.run_page(PAGE), [{"in": .25}, {"in": .25, "reverseTrim": .25},
                                               {"in": .25, "mediaStart": .5}, True, .5, [-9.5, -5],
                                               {"t": .5, "v": .6}, {"t": .5, "v": [2, 3]}])

    def test_viewport_only_sends_latest_waiting_seek(self):
        self.assertEqual(self.run_page("""<!doctype html><body>waiting<script type="module">
import { ViewportSocket } from "./ws.js";
const sent = [];
window.WebSocket = class extends EventTarget {
  static OPEN = 1;
  readyState = 1;
  send(data) { sent.push(JSON.parse(data).requestId); }
};
const client = new ViewportSocket({ frame() {}, status() {} });
const receive = data => client.socket.dispatchEvent(new MessageEvent("message", { data }));
const seek = () => client.send({cmd:"seek", t:.1});
seek();
seek();
client.send({cmd:"ram_preview"});
seek();
receive(JSON.stringify({type:"frame", requestId:3, ram:true}));
receive(new ArrayBuffer(4));
seek();
receive(JSON.stringify({type:"frame", requestId:1, ram:false}));
receive(new ArrayBuffer(4));
client.send({cmd:"preview_patch"});
seek();
receive(JSON.stringify({type:"error", requestId:5}));
document.body.textContent = JSON.stringify(sent);
</script>"""), [1, 3, 5, 7])
