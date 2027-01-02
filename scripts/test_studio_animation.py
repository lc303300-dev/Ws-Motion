"""Optional UI regression. Run python -m unittest scripts.test_studio_animation."""
import html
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
    def run_page(self, page, *, virtual_ms=0):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as temp:
            folder = Path(temp)
            site = folder / "web"
            shutil.copytree(ROOT / "motionforge/studio/web/js", site)
            page = page.replace("<body>", """<link rel="icon" href="data:,"><body><script>
  addEventListener("error", e => { document.body.textContent = "Error " + (e.error?.stack || e.message); });
  addEventListener("unhandledrejection", e => { document.body.textContent = "Rejected " + (e.reason?.stack || e.reason); });
</script>""", 1)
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
                        *([f"--virtual-time-budget={virtual_ms}"] if virtual_ms else []),
                        "--dump-dom", f"http://127.0.0.1:{server.server_port}/"], encoding="utf-8",
                        errors="replace", env={**os.environ, "TEMP": temp, "TMP": temp}, capture_output=True,
                        timeout=30, check=True)
                finally:
                    server.shutdown()
                    worker.join()
            body = result.stdout.split("<body>")[-1].split("</body>")[0]
            self.assertTrue(body.startswith(("[", "{")), result.stderr[-1000:] + body[:800])
            return json.loads(html.unescape(body))

    def test_editor_modules(self):
        self.assertEqual(self.run_page(PAGE), [{"in": .25}, {"in": .25, "reverseTrim": .25},
                                               {"in": .25, "mediaStart": .5}, True, .5, [-9.5, -5],
                                               {"t": .5, "v": .6}, {"t": .5, "v": [2, 3]}])

    def test_compiled_timeline_preserves_parent_order_and_live_overrides(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { compileComp, evaluateComp } from "./timeline_eval.js";
const comp={duration:1000, layers:[{id:"parent", enabled:false, transform:{x:13}}]};
for(let i=999;i>=0;i--) comp.layers.push({id:String(i),parent:"parent",in:i,out:i+1,transform:{x:i}});
comp.layers.push({id:"above",in:415,out:800});
const overrides=new Map(), compiled=compileComp(comp);
let matches=true;
for(const time of [-.01,0,.5,1,414.9,415,516.9,799,800,999,1000]){
  overrides.set("parent",{x:time});
  const a=evaluateComp(comp,time,overrides),b=evaluateComp(comp,time,overrides,compiled);
  if(JSON.stringify(a)!==JSON.stringify(b)) matches=false;
}
document.body.textContent=JSON.stringify([matches,compiled.at(711).map(l=>l.id),compiled.at(1000).length]);
</script>""")
        self.assertEqual(result, [True, ["711", "above"], 0])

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

    def test_nine_decimal_cuts_match_composition_samples(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { frameCount } from "./media-time.js";
import { compileComp, evaluateComp } from "./timeline_eval.js";
import { sourceTime } from "./gpu_player.js";
const rates=[24,25,30,60,24000/1001,30000/1001,60000/1001,120,240];
const ok=rates.every(fps=>{
  const t=2/fps, cut=Number(t.toFixed(9));
  const layers=[{id:"A",out:cut},{id:"B",in:cut}];
  for(let i=0;i<18;i++) layers.push({id:String(i),enabled:false});
  const comp={duration:2,layers};
  return frameCount(cut,fps)===2 && frameCount(cut+.000001,fps)===3 &&
    [null,compileComp(comp)].every(plan=>evaluateComp(comp,t,null,plan).map(x=>x.layer.id).join("")==="B");
});
document.body.textContent=JSON.stringify([ok,sourceTime({in:.1,loop:true},.3,.2,30)]);
</script>""")
        self.assertEqual(result,[True,0])

    def test_priority_spans_and_navigation_across_gaps(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { pictureSpans, spanIndex } from "./timeline-spans.js";
import { clipNeighbors } from "./cut.js";
let seed=92;
const rand=()=> (seed=seed*16807%2147483647)%411;
let correct=true;
for(let trial=0;trial<45;trial++){
  const items=Array.from({length:trial*4},()=>{const start=rand()-5;return {start,end:start+rand()%37}});
  const spans=pictureSpans(items,400);
  for(let i=0;i<400;i++) {
    const x=spans[spanIndex(spans,i)];
    if(!x || x.end<=i || x.item!==items.find(e=>e.start<=i && i<e.end)) correct=false;
  }
}
const spec={meta:{duration:8,fps:24},compositions:{main:{layers:[
  {id:"insert",type:"video",in:2,out:3},{id:"base",type:"video",in:1,out:6},
  {id:"tail",type:"video",in:7,out:8}
]}}};
const steps=[0,1,2.9,3,6,7,8].map(t=>{
  const {prev,next,current}=clipNeighbors(spec,t);
  return [current.item?.layer.id??"",prev,next];
});
document.body.textContent=JSON.stringify([correct,steps]);
</script>""")
        self.assertEqual(result, [True, [["", None, 1], ["base", None, 2], ["insert", 1, 3],
                                        ["base", 2, 7], ["", 3, 7], ["tail", 3, None], ["tail", 3, None]]])

    def test_frame_cache_tracks_nested_and_indirect_inputs_only_where_relevant(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import { frameInputs, sameInputs } from "./preview-inputs.js";
const p={projectId:"demo",mediaRevision:1,assets:{plate:{url:"one"}},spec:{
  meta:{duration:2,fps:24}, assets:{plate:{src:"same.mp4"}}, compositions:{
    main:{layers:[{id:"control",type:"null",enabled:false,transform:{x:3}},
      {id:"title",type:"precomp",compId:"inner",parent:"control",out:1},
      {id:"end",type:"text",text:"end",in:1}]},
    inner:{layers:[{id:"plate",type:"video",assetId:"plate"}]}
  }}};
const test=fn=>{
  const next=structuredClone(p);
  fn(next);
  return [0,24].map(f=>sameInputs(frameInputs(p,f),frameInputs(next,f)));
};
document.body.textContent=JSON.stringify([
  frameInputs(p,0)===frameInputs(p,23),
  test(n=>n.spec.compositions.inner.layers[0].mediaStart=1),
  test(n=>n.spec.compositions.main.layers[0].transform.x=9),
  test(n=>n.assets.plate.url="two"),
  test(n=>n.spec.compositions.main.layers[2].text="new"),
  test(n=>n.mediaRevision++), test(n=>n.revision=3)
]);
</script>""")
        self.assertEqual(result,[True, [False, True], [False, True], [False, True],
                                 [True, False], [False, False], [True, True]])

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

    def test_motion_warmup_and_scrub_cache(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import {warmRange, RAMPlayer} from "./ram_player.js";
const next = (ranges, at, total=360, cut=false, cursor=at) =>
  warmRange(ranges, at, total, 24, "half", cut, cursor);
const ram = new RAMPlayer(()=>{},()=>{},()=>{});
ram.setProject({projectId:"first", revision:2});
ram.accept({revision:2,frameIndex:5}, new Blob(["a"]), "half");
const hit = ram.cachedFrame(2,"half",5)?.size;
const miss = !ram.cachedFrame(2,"quarter",5) && !ram.cachedFrame(1,"half",5);
ram.setProject({projectId:"second", revision:2});
document.body.textContent = JSON.stringify([
  next([[0,96]],0), next([[0,96]],0,360,true), next([[0,96]],0,1500),
  next([[200,360]],200), next([[200,220],[225,360]],200),
  next([],200,360,false,560), next([[0,360]],0),
  hit,miss,!ram.cachedFrame(2,"half",5)
]);
</script>""")
        self.assertEqual(result, [[96,112], None, None, [0,16], [220,225], None, None, 1, True, True])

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

    def test_proxy_upgrades_keep_the_decoder_and_latest_seek(self):
        data = self.run_page("""<!doctype html><body>waiting<script type="module">
import { GPUPlayer } from "./gpu_player.js";
const player = new GPUPlayer(document.createElement("canvas"), {});
const asset = {url: "original", proxyUrl: "/media-proxy/v?project=first", duration: 8};
const layer = {id:"shot", type:"video", assetId:"v"};
const project = {assets:{v:asset}, spec:{compositions:{main:{layers:[]}}}};
const original = document.createElement.bind(document);
document.createElement = type => type !== "video" ? original(type) : Object.assign(new EventTarget(), {
  readyState: 3, currentTime: 0, paused: true, load(){}, play(){return Promise.resolve()},
  pause(){}, removeAttribute(){}
});
player._scheduleRedraw = () => {};
player.setProject(project);
const entry = player._videoEntry("main/shot", layer, asset);
entry.el.currentTime = 2;
entry.pendingTime = 3;
player.upgradeProxy("v");
const target = entry.preseekTarget;
const url = entry.el.src;
player.setProject(project);
const reused = player._videoEntry("main/shot", layer, asset) === entry;
for (const t of [1, 4, 1]) player._syncVideo("main/shot", layer, asset, t, false);
entry.el.dispatchEvent(new Event("seeked"));
const end = entry.el.currentTime;
player._syncVideo("main/shot", layer, asset, end, true, 2);
const rate = entry.el.playbackRate;
player.setProject(null);
document.body.textContent = JSON.stringify({target, url, reused, end, rate, size:player.videos.size});
</script>""")
        self.assertEqual(data, {"target": 3, "url": "/media-proxy/v?project=first&_p=1",
                                "reused": True, "end": 1, "rate": 2, "size": 0})

    def test_repeated_precomp_keeps_separate_video_times_and_plate_colors(self):
        data = self.run_page("""<!doctype html><body>waiting<script type="module">
import {GPUPlayer} from "./gpu_player.js";
const player = new GPUPlayer(document.createElement("canvas"), {});
const size = {width:16,height:16};
const comp = {...size,duration:4};
const first = {id:"first", type:"precomp",compId:"nested",playbackRate:2};
const second = {...first,id:"second",mediaStart:3,playbackRate:-1};
const a = {id:"base",type:"solid",fill:"#000000"};
const b = {id:"color",type:"solid",fill:{k:[{t:0,v:"#ff0000"},{t:1,v:"#0000ff"}]}};
const video = {id:"v",type:"video",assetId:"v"};
player.project = {assets:{v:{duration:4}},spec:{meta:{fps:24,renderCanvas:size,designCanvas:size},
  compositions:{main:{...comp,layers:[first,second,a,b]},nested:{...comp,layers:[video]}}}};
const requests=[];
player._syncVideo = (path,layer,asset,t,playing,rate) => {requests.push([path,t,rate]); return null;};
const colors=[0,1].map(t=>{player.renderFrame(t);return [...player.ctx.getImageData(2,2,1,1).data];});
document.body.textContent = JSON.stringify({colors,requests});
</script>""")
        self.assertEqual(data["colors"], [[255,0,0,255], [0,0,255,255]])
        self.assertEqual(data["requests"], [["main/first/v",0,2], ["main/second/v",3,-1],
                                            ["main/first/v",2,2], ["main/second/v",2,-1]])

    def test_preview_memory_limits_and_project_scope(self):
        data = self.run_page("""<!doctype html><body>waiting<script type="module">
import {PreviewBitmaps} from "./preview-bitmaps.js";
import {RAMPlayer} from "./ram_player.js";
const pool = new PreviewBitmaps(8,2);
let released = [];
async function load(key) {
  const bitmap = {width:1,height:1,close(){released.push(key)}};
  await pool.load(key, async()=>bitmap, ()=>{}).promise;
}
pool.beginFrame();
await load("one"); await load("two");
pool.endFrame();
pool.beginFrame();
pool.get("one");
await load("three");
pool.endFrame();
const bytes = pool.bytes;
const before = released.slice();
const late = load("old");
pool.reset(true);
await late;
const ram = new RAMPlayer(()=>{},()=>{},()=>{});
const project = {projectId:"first",revision:1,fingerprint:"hash",spec:{meta:{fps:30,duration:5,
  renderCanvas:{width:8192,height:8192}}},previewQualities:{full:{scale:1,maxEdge:8192}}};
ram.setProject(project);
ram._cacheBlob(1,"full",0,{},new Blob(["old"]));
const kept = !ram.setProject(project) && ram.blobBytes===3;
const ranges = [];
ram.begin(req=>ranges.push([req.frameStart,req.frameEnd]),{...project,projectId:"second"},0,"full");
ram.stop();
document.body.textContent=JSON.stringify({bytes,before,released,kept,remaining:ram.blobBytes,ranges});
</script>""")
        self.assertEqual(data, dict(bytes=8, before=["two"], released=["two","one","three","old"],
                                    kept=True, remaining=0, ranges=[[0,3]]))

    def test_software_grade_matches_separate_and_mixed_tables_with_alpha(self):
        result = self.run_page("""<!doctype html><body>waiting<script type="module">
import {colorSource} from "./cut-color.js";
const canvas=document.createElement("canvas");
canvas.width=256;canvas.height=2;
const ctx=canvas.getContext("2d");
const raw=ctx.createImageData(256,2);
for(let i=0;i<256;i++){
  raw.data.set([i,255-i,(i*37)%256,255],i*4);
  raw.data.set([i,255-i,(i*37)%256,128],(256+i)*4);
}
ctx.putImageData(raw,0,0);
const original=HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext=function(type,...args){
  return type==="webgl2"?null:original.call(this,type,...args);
};
const layer={type:"video",id:"test",assetId:"base",grade:{enabled:true}};
let done, requests=0, swap=false;
window.fetch=async()=>{
  requests++;
  const table=new Uint8Array(33**3*3);
  for (let b=0,k=0;b<33;b++) for(let g=0;g<33;g++) for(let r=0;r<33;r++,k+=3){
    const c=[255-r*7,g*7,255-b*6];
    table.set(swap?[c[1],c[2],c[0]]:c,k);
  }
  return {ok:true,arrayBuffer:async()=>table.buffer};
};
const player={project:{projectId:"unit",spec:{assets:{base:{}}}},_scheduleRedraw:()=>done()};
const output=[];
for (let rev=1;rev<=3;rev++){
  player.project.revision=rev;swap=rev!==1;
  const ready=new Promise(resolve=>{done=resolve});
  const draw=()=>colorSource(player,layer,0,canvas,256,2);
  draw();await ready;
  for(let repeat=0;repeat<2;repeat++){
    const data=draw().getContext("2d").getImageData(0,0,256,2).data;
    let error=0;
    for(let i=0;i<data.length;i+=4){
      const c=[255-raw.data[i]*224/255,raw.data[i+1]*224/255,255-raw.data[i+2]*192/255];
      const expected=swap?[c[1],c[2],c[0]]:c;
      if(data[i+3]!==raw.data[i+3]) throw Error("alpha");
      for(let j=0;j<3;j++)error=Math.max(error,Math.abs(data[i+j]-Math.round(expected[j])));
    }
    output.push(error);
  }
}
document.body.textContent=JSON.stringify({requests,output});
</script>""")
        self.assertEqual(result["requests"], 3)
        self.assertLessEqual(max(result["output"]), 2)

    def test_audio_denied_does_not_freeze_video_and_next_gesture_recovers(self):
        data = self.run_page("""<!doctype html><body>waiting<script type="module">
import {PreviewAudio} from "./preview-audio.js";
let user=false,fetches=0;
window.fetch=async url=>{fetches++;return {ok:true,arrayBuffer:async()=>new ArrayBuffer(16)}};
window.AudioContext=class {
  constructor(){this.state="suspended";}
  resume(){
    if(!user)return new Promise(()=>{});
    this.state="running";return Promise.resolve();
  }
  async decodeAudioData(){return {duration:5,length:48000,numberOfChannels:2};}
};
const audio=new PreviewAudio(), project={spec:{meta:{duration:5},audio:{tracks:[{assetId:"sound",dur:5}]}},
  assets:{sound:{url:"x"}}};
const blocked=await audio.prepare(project,0), before=fetches, issue=audio.notice;
audio.stop();user=true;
const recovered=await audio.prepare(project,0);
document.body.textContent=JSON.stringify({blocked,before,issue,recovered,fetches,notice:audio.notice});
</script>""", virtual_ms=1500)
        self.assertFalse(data["blocked"])
        self.assertIn("静音",data["issue"])
        self.assertTrue(data["recovered"])
        self.assertEqual((data["before"],data["fetches"],data["notice"]),(0,1,""))

    def test_audio_window_shared_decodes_trim_fades_and_late_stop(self):
        data = self.run_page("""<!doctype html><body>waiting<script type="module">
import {PreviewAudio,prefetchAudio} from "./preview-audio.js";
const fetches=[], starts=[], ramps=[];
let decodes=0, contexts=0, stops=0;
window.fetch = async url => {fetches.push(url);return {ok:true,arrayBuffer:async()=>new ArrayBuffer(32)};};
window.AudioContext = class {
  constructor() {contexts++;this.state="running";this.currentTime=0;}
  async resume(){}
  async decodeAudioData(){decodes++;return {duration:10,length:480000,numberOfChannels:2};}
  createBufferSource(){return {start(...args){starts.push(args)},stop(){stops++},disconnect(){},connect(n){return n}};}
  createGain(){return {gain:{setValueAtTime(v,t){ramps.push([v,t]);},linearRampToValueAtTime(){}},connect(n){return n}};}
};
const assets={},tracks=[];
for (const [id,start] of [["past",0],["now",10],["later",19],["off",10]]) {
  assets[id]={url:id};tracks.push({assetId:id,start,dur:5,enabled:id!=="off",mediaStart:1,fadeIn:2,fadeOut:1});
}
const project={spec:{meta:{duration:25},audio:{tracks}},assets};
prefetchAudio(project,11);
const a=new PreviewAudio(), b=new PreviewAudio();
await a.prepare(project,11);
a.play(.04,11);
const initial=fetches.slice();
a.advance(14);
a.stop();
await b.prepare(project,11);
b.play(.04,11);
b.stop();
await Promise.resolve();
await Promise.resolve();
document.body.textContent=JSON.stringify({initial,fetches,decodes,contexts,stops,starts,ramps});
</script>""")
        self.assertEqual(data["initial"], ["now"])
        self.assertEqual(data["fetches"], ["now","later"])
        self.assertEqual((data["contexts"],data["stops"],data["decodes"],len(data["starts"])),(1,2,2,2))
        for start, offset, length in data["starts"]:
            self.assertAlmostEqual(start,.04)
            self.assertEqual((offset,length),(2,4))
        self.assertEqual(data["ramps"][0][0],.5)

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
main.layers[0].effects = [{type:"glow",radius:4}];
out.push(!!precisionReason(spec));
spec.compositions.hidden = {...main};
main.layers = [{id:"hidden",type:"precomp",compId:"hidden",enabled:false}];
out.push(precisionReason(spec));
main.layers[0].enabled = true;
out.push(!!precisionReason(spec));
main.layers = [{id:"end",type:"solid",out:2,effects:layer.effects}];
out.push(precisionReason(spec),pixel(1,2,2));
document.body.textContent=JSON.stringify(out);
</script>""")
        self.assertEqual(result[:2], ["", [0, 0, 0, 255]])
        self.assertIn(result[2], ([128, 0, 127, 255], [127, 0, 128, 255]))
        self.assertEqual(result[3:], [[0, 0, 0, 255], [255, 0, 0, 255], True,
                                      [128, 128, 128, 255], True, "", True, "", [255, 0, 0, 255]])
