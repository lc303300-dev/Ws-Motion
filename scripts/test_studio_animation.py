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

GPU_PAGE = """<!doctype html><body>waiting<script type="module">
import { GPUPlayer } from "./gpu_player.js";
const canvas = document.createElement("canvas");
const player = new GPUPlayer(canvas, {});
const size = {width: 16, height: 16};
const video = {id: "clip", type: "video", assetId: "v", in: 0, out: 1};
const main = {...size, duration: 4, layers: [
  {id: "prev", type: "solid", fill: "#ff0000", out: 1},
  {id: "next", type: "precomp", compId: "nested", in: 1, out: 2},
  {id: "still", type: "image", assetId: "i", in: 2, out: 3},
]};
player.project = {assets: {v: size, i: {url: "still"}}, spec: {
  meta: {fps: 30, designCanvas: size, renderCanvas: size},
  compositions: {main, nested: {...size, duration: 1, layers: [video]}},
}};
// Control decode timing independently of the host's codec and network speed.
let now = 0;
performance.now = () => now;
const el = Object.assign(document.createElement("canvas"), size, {
  readyState: 1, videoWidth: 16, videoHeight: 16,
});
el.getContext("2d").fillStyle = "#00ff00";
el.getContext("2d").fillRect(0, 0, 16, 16);
const entry = {el, posterBitmap: null, posterTime: 0, duration: 1};
player._syncVideo = () => entry;
const still = {...size, bitmap: null};
player._loadImage = () => still;
function pixel(t) {
  player.renderFrame(t, {playing: true});
  return [...player.ctx.getImageData(4, 4, 1, 1).data];
}
const pixels = {before: pixel(.97), waitingVideo: pixel(1)};
el.readyState = 2;
pixels.decoded = pixel(1.03);
pixels.waitingImage = pixel(2);
still.failed = true;
pixels.failed = pixel(2.1);
still.failed = false;
pixel(1.9);
pixel(2);
now += 300;
pixels.timeout = pixel(2.3);
entry.posterBitmap = el;
el.readyState = 1;
pixels.poster = pixel(1);
pixels.gap = pixel(3);
entry.posterBitmap = null;
video.transform = {opacity: 0};
pixel(.97);
pixels.hidden = pixel(1);
// A native video clock can reach the end before the last timeline tick.
// play() on an ended element would rewind to the (black) opening frame.
video.transform = {};
delete player._syncVideo;
player._videoEntry = () => entry;
entry.posterBitmap = Object.assign(document.createElement("canvas"), size);
Object.assign(el, {
  readyState: 4, paused: true, ended: true, currentTime: 1, duration: 1,
  play() { this.currentTime = 0; this.readyState = 1; return Promise.resolve(); },
});
pixels.lastFrame = pixel(1.97);
pixels.endTime = el.currentTime;
el.readyState = 1;
pixels.stalePoster = pixel(1.98);
el.readyState = 4;
pixel(1);
pixels.replayTime = el.currentTime;
document.body.textContent = JSON.stringify(pixels);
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
            page = page.replace("<body>", '<link rel="icon" href="data:,"><body>', 1)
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
            self.assertTrue(body.startswith(("[", "{")), result.stderr[-1000:] + body[:100])
            return json.loads(body)

    def test_editor_modules(self):
        self.assertEqual(self.run_page(PAGE), [{"in": .25}, {"in": .25, "reverseTrim": .25},
                                               {"in": .25, "mediaStart": .5}, True, .5, [-9.5, -5],
                                               {"t": .5, "v": .6}, {"t": .5, "v": [2, 3]}])

    def test_motion_skips_cut_effects_and_scrub_keeps_release_frame(self):
        result = self.run_page(r"""<!doctype html><body>waiting<script type="module">
import { Timeline } from "./timeline.js";
const timeline = Object.create(Timeline.prototype);
const calls = [], queued = [];
window.requestAnimationFrame = cb => queued.push(cb);
timeline.node = document.createElement("div");
timeline.callbacks = {seek:(t,settled)=>calls.push([t,settled])};
timeline.drag = {kind:"seek"};
timeline.at = e => e.clientX;
for (let i=1;i<=10;i++) timeline.move({clientX:i});
queued.shift()();
timeline.move({clientX:11});
timeline.up({clientX:12,pointerId:1});
queued.shift()();
const effects = performance.getEntriesByType("resource").some(e =>
  /\/(cut-effects|cut-live|cut-playback|neural)[.]js/.test(e.name));
document.body.textContent = JSON.stringify([calls,effects]);
</script>""")
        self.assertEqual(result, [[[10, False], [12, True]], False])

    def test_shot_strip_starts_at_first_visible_frame(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { Timeline } from "./timeline.js";
const strip = Object.create(Timeline.prototype);
strip.duration = 5;
strip.assets = {};
strip.project = {meta:{fps:50}, compositions:{main:{layers:[
  {id:"front",type:"video",in:1.001,out:2.24},
  {id:"base",type:"video",in:0,out:5,mediaStart:3}
]}}};
const fragment = document.createDocumentFragment();
strip.shots(fragment);
document.body.textContent = JSON.stringify([...fragment.querySelectorAll(".shot")]
  .map(el => [el.dataset.layer, Number(el.dataset.seek)]));
</script>""")
        self.assertEqual(result, [["base", 0], ["front", 1.02], ["base", 2.24]])

    def test_cut_speed_keeps_following_clip_and_source_clock(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import {speedPanel} from "./cut-speed.js";
import {speedPoints, timedLayer, portionOfRamp} from "./cut-retime.js";
import {valueAt} from "./timeline_eval.js?v=2";
const left={id:"a",type:"video",assetId:"clip",in:0,out:10,mediaStart:3};
const right={...left,id:"b",in:10,out:16};
const spec={meta:{duration:16,fps:25},assets:{clip:{duration:30}},
            compositions:{main:{layers:[left,right]}}};
let next;
speedPanel(document.body,spec,{layer:left,start:0,end:10,item:{}},l=>next=l);
const speed=document.querySelector('.speed-regular input[type=number]');
speed.value=2;
speed.dispatchEvent(new Event("change"));
document.querySelector(".speed-panel .primary").click();
const pts=[[0,1],[.4,.25],[.6,.25],[1,1]];
const ramp=timedLayer(left,0,10,3,pts);
const a=portionOfRamp(ramp,0,3.6),b=portionOfRamp(ramp,3.6,10);
let maxError=0;
for(let i=0;i<=250;i++){
  const t=i/25;
  maxError=Math.max(maxError,Math.abs(valueAt((t<3.6?a:b).timeRemap,t)-valueAt(ramp.timeRemap,t)));
}
document.body.textContent=JSON.stringify([next.out,next.playbackRate,right.in,spec.meta.duration,
  speedPoints(ramp).length,maxError<.00001]);
</script>""")
        self.assertEqual(result, [5, 2, 10, 16, 4, True])

    def test_align_and_preserve_motion(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { alignDelta, canMove, canvasBox, references, snapMove } from "./alignment.js";
import { inverseVector } from "./gizmo.js";
import { transformPatch } from "./inspector.js";
const box = {id:"a", vertices:[[10,20],[15,10],[35,20],[30,30]], parentMatrix:[0,2,-3,0,8,9]};
const target = canvasBox({width: 105, height:100});
const other = {id:"b",vertices:[[41,30],[60,60]]};
const diff = alignDelta(box,target,"center");
const layers = [{id:"a"}, {id:"b"}, {id:"c", parent:"a"}, {id:"d", parent:"c"}];
const layer = {transform:{x:{k:[{t:0,v:1,ease:"linear"},{t:2,v:9}],loop:"pingpong"},
  scale:{k:[{t:0,v:[50,50]},{t:2,v:[150,150]}]}}};
const all = transformPatch(layer,3,1,25,{x:12,scale:[200,200]},true)[0].value;
document.body.textContent=JSON.stringify({diff, local: inverseVector(box.parentMatrix,...diff),
  align: ["left","right","centerX","top","bottom","centerY"].map(cmd=>alignDelta(box,other,cmd)),
  hits: references(layers,[box,other,{id:"c"},{id:"d"}],"a").map(b=>b.id),
  singular: canMove({parentMatrix:[1,2,2,4]}),
  snap: snapMove(box,[target],[28,32],3).offset, outside: snapMove(box,[target],[25,34],3).offset,
  all, single:transformPatch(layer,3,1,25,{x:12},false)[0].value.x.k, original:layer.transform.x.k.length});
</script>""")
        self.assertEqual(result["diff"], [30, 30])
        self.assertEqual(result["local"], [15, -10])
        self.assertEqual(result["align"], [[31, 0], [25, 0], [28, 0], [0, 20], [0, 30], [0, 25]])
        self.assertEqual(result["hits"], ["b"])
        self.assertFalse(result["singular"])
        self.assertEqual(result["snap"], [30, 30])
        self.assertEqual(result["outside"], [25, 34])
        self.assertEqual(result["all"]["x"], {"k": [{"t": 0, "v": 8, "ease": "linear"},
                                                    {"t": 2, "v": 16}], "loop": "pingpong"})
        self.assertEqual([k["v"] for k in result["all"]["scale"]["k"]], [[100, 100], [300, 300]])
        self.assertEqual(result["single"][1], {"t": 1, "v": 12})
        self.assertEqual(result["original"], 2)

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

    def test_gpu_cut_waits_for_media(self):
        red, green, black = [255, 0, 0, 255], [0, 255, 0, 255], [0, 0, 0, 255]
        self.assertEqual(self.run_page(GPU_PAGE), {
            "before": red, "waitingVideo": red, "decoded": green, "waitingImage": green,
            "failed": black, "timeout": black, "poster": green, "gap": black, "hidden": black,
            "lastFrame": green, "endTime": 1, "stalePoster": green, "replayTime": 0,
        })

    def test_gpu_animated_mask_fill_and_overlay(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { GPUPlayer, precisionReason } from "./gpu_player.js";
const player = new GPUPlayer(document.createElement("canvas"), {});
const size = {width: 16, height: 16};
const keys = (a,b) => ({k:[{t:0,v:a},{t:1,v:b}]});
const rect = x => "M 0 0 L "+x+" 0 L "+x+" 16 L 0 16 Z";
const layer = {id:"moving",type:"image",assetId:"i",out:2,
  masks:[{path:keys(rect(2),rect(14))}],
  effects:[{type:"ramp",start:[0,0],end:[16,0],color:"#ff0000",color2:"#ff0000",opacity:keys(0,1)}]};
const main = {...size,duration:2,layers:[layer]};
const spec = {meta:{fps:25,designCanvas:size,renderCanvas:size},compositions:{main}};
const bitmap = Object.assign(document.createElement("canvas"),size);
const ctx = bitmap.getContext("2d");
ctx.fillStyle = "#0000ff";
ctx.fillRect(0,0,16,8);
player._loadImage = () => ({...size,bitmap});
player._getSprite = () => {throw Error("unexpected static bake")};
player.setProject({spec,assets:{i:{url:"image"}}});
function pixel(t,x,y) {
  player.renderFrame(t,{playing:true});
  return [...player.ctx.getImageData(x,y,1,1).data];
}
const out = [precisionReason(spec),pixel(0,3,2),pixel(.5,3,2),pixel(.5,3,6),pixel(1,5,2)];
layer.masks[0].path = keys(rect(3),"M 0 0 Q 3 4 5 6 Z");
out.push(!!precisionReason(spec));
main.layers = [{id:"sky",type:"shape",path:rect(16),fill:keys("#000000","#ffffff"),out:2}];
out.push(pixel(.5,2,2));
main.layers = [{id:"end",type:"solid",out:2,effects:layer.effects}];
out.push(precisionReason(spec),pixel(1,2,2));
document.body.textContent=JSON.stringify(out);
</script>""")
        self.assertEqual(result[:2], ["", [0, 0, 0, 255]])
        self.assertIn(result[2], ([128, 0, 127, 255], [127, 0, 128, 255]))
        self.assertEqual(result[3:], [[0, 0, 0, 255], [255, 0, 0, 255], True,
                                      [128, 128, 128, 255], "", [255, 0, 0, 255]])
