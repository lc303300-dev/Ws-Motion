"""Frame-numbered test cards through Studio's HTTP range server and Chromium's real video decoder."""

from fractions import Fraction
import wave

import av
import numpy as np
from PIL import Image

from motionforge.io import atomic_json
from scripts.clock_cards import clock_cards
from scripts.test_three_studio import StudioBrowser


def _cards(path, rate=24, count=120):
    webm = path.suffix == ".webm"
    with av.open(str(path), "w") as out:
        v = out.add_stream("libvpx-vp9" if webm else "libx264", rate=rate)
        v.width, v.height = 256, 128
        if webm:
            v.pix_fmt = "yuva420p"
            v.options = {"deadline": "realtime", "auto-alt-ref": "0", "g": "15"}
        else:
            v.options = {"crf": "12", "g": "48", "sc_threshold": "0"}
        for i in range(count):
            pixels = np.zeros((128, 256, 3), dtype=np.uint8)
            for j in range(8):
                pixels[:, j*32:(j+1)*32] = 235 if ((i+1) >> j) & 1 else 16
            out.mux(v.encode(av.VideoFrame.from_ndarray(pixels, format="rgb24")))
        out.mux(v.encode())


class PlaybackBrowser(StudioBrowser):
    def fixture(self):
        _cards(self.spec.parent / "coded.mp4")
        size = dict(width=256, height=128)
        shot = dict(type="video", assetId="v", fit="cover")
        main = [dict(shot, id="opening", out=2, mediaStart=1),
                dict(shot, id="cut", **{"in": 2}, mediaStart=.5)]
        atomic_json(self.spec, dict(schemaVersion="1.0",
            meta=dict(designCanvas=size, renderCanvas=size, fps=24, duration=4),
            assets=dict(v=dict(type="video", src="coded.mp4")),
            compositions=dict(main=dict(**size, duration=4, layers=main))))

    def setUp(self):
        super().setUp()
        self.call("Page.navigate", url=self.address + "/api/project?project=demo")
        self.wait(lambda: self.js("location.pathname==='/api/project' && document.readyState==='complete'"))
        self.js("""(async () => {
          const {GPUPlayer} = await import("/static/js/gpu_player.js");
          const source = await fetch("/api/project?project=demo").then(r=>r.json());
          const player = new GPUPlayer(document.createElement("canvas"), {});
          const frame = () => {
            const width = player.canvas.width;
            const data = player.ctx.getImageData(0, 4, width, 1).data;
            let bits = 0;
            for (let j=0; j<8; j++) if (data[4*Math.floor(width*(j+.5)/8)]>127) bits |= (1<<j);
            return bits-1;
          };
          Object.assign(window,{player,source,frame});
        })()""")

    def test_strip_reads_one_row_in_timeline_order_without_loading_another_video(self):
        data = self.js("""(async () => {
          const {stripArt} = await import("/static/js/strip.js");
          const host = document.createElement("div");
          host.style.cssText = "position:fixed;left:0;top:0";
          document.body.append(host);
          for (const opts of [{playbackRate:-1,reverseTrim:.25}, {loop:true,mediaStart:4.5},
                {timeRemap:{k:[{t:2,v:3},{t:3,v:1}]}}, {playbackRate:.5,mediaStart:1}]) {
            stripArt(host, source.assets.v, {type:"video",in:2,...opts}, 1, 2);
            host.lastChild.style.cssText = "display:block;width:160px;height:20px;overflow:hidden";
          }
          const until = performance.now() + 5000;
          while(host.querySelectorAll("img").length !== 16 && performance.now()<until)
            await new Promise(r=>requestAnimationFrame(r));
          const ctx = document.createElement("canvas").getContext("2d"), frames = [];
          for (const img of host.querySelectorAll("img")) {
            await img.decode();
            ctx.drawImage(img, 0, 0, 160, 76);
            const row = ctx.getImageData(0, 4, 160, 1).data;
            let bits=0;
            for(let j=0;j<8;j++) if (row[4*(20*j+10)]>127) bits|=(1<<j);
            frames.push(bits-1);
          }
          const paths=performance.getEntriesByType("resource").map(e=>new URL(e.name).pathname);
          return [frames, paths.filter(p=>p==="/api/timeline-strip/v").length,
                  paths.filter(p=>p.startsWith("/media")).length];
        })()""")
        self.assertEqual(data, [[110,104,98,92, 111,117,3,9, 66,54,42,30, 25,28,31,34], 4, 0])

    def test_timeline_zoom_keeps_selection_and_only_refreshes_thumbnail_density(self):
        for mode, selector in (("motion", ".shot"), ("cut", ".cut-block.picture, .picture .cut-block")):
            with self.subTest(mode=mode):
                self.call("Page.navigate", url=self.address + "/?project=demo&mode=" + mode)
                self.wait(lambda: self.js(f"location.pathname==='/' && location.search.endsWith('{mode}')"
                                          f" && document.querySelector('#timeline {selector}')"
                                          "?.querySelector('.strip-art img')!=null"))
                before = self.js(f"""(() => {{
                  const row = document.querySelector('#timeline {selector}');
                  window.stripRow=row;
                  const ruler = document.querySelector('.ruler .timeline-track');
                  const mark = document.createElement('div');
                  mark.id = 'keep-marker';
                  ruler.append(mark);
                  const width = ruler.clientWidth;
                  document.getElementById('zoom-in').click();
                  return [width, ruler.clientWidth, row.isConnected, mark.isConnected];
                }})()""")
                self.assertAlmostEqual(before[0]*2, before[1], delta=2)
                self.assertEqual(before[2:], [True, True])
                self.js("document.getElementById('zoom-fit').click()")
                if mode == "motion":
                    self.js("document.querySelectorAll('.shot')[1].click()")
                    self.wait(lambda: self.js("document.querySelector('.clip[data-layer=cut]') != null"))
                    self.assertTrue(self.js("document.querySelectorAll('.shot')[1].classList.contains('selected')"))
                self.js("new Promise(r=>setTimeout(r,300))")
                self.assertTrue(self.js("stripRow.isConnected && !!document.getElementById('keep-marker')"))
                self.assertTrue(self.js("Array.from(document.querySelectorAll('#timeline .strip-art')).every("
                                        "node=>node.querySelectorAll('img').length<=12)"))

    def test_scrub_uses_last_requested_frame(self):
        self.assertEqual(self.js("source.assets.v.fps"), 24)
        data = self.js("""(async () => {
          const results = [];
          player.setProject(source);
          const jumps = [[39],[9,80,9],[60,47,52],[39,95],[4,94,18,47],[48],[30,69,49]];
          for (const indexes of [...jumps, ...Array.from({length:96}, (_,i)=>[i])]) {
            for (const i of indexes) player.seek(i/24, false);
            const i = indexes.at(-1);
            const entry = player.videos.get(i < 48 ? "main/opening" : "main/cut");
            const deadline = performance.now()+3000;
            while ((entry.el.readyState<2 || entry.seeking || entry.el.seeking || entry.pendingTime!==null)
                   && !entry.el.error && performance.now()<deadline) {
              await new Promise(r=>requestAnimationFrame(r));
            }
            await new Promise(r=>requestAnimationFrame(r));
            results.push([i, frame(), entry.el.error?.code||0]);
          }
          player.setProject(null);
          return results;
        })()""")
        for i, decoded, error in data:
            self.assertEqual(error, 0, data)
            self.assertEqual(decoded, i+24 if i < 48 else i-36, data)

    def test_mid_clip_start_and_playing_cut(self):
        data = self.js("""(async () => {
          const frames = [];
          player.setProject(source, 1.5);
          player.onFrame = ({t}, playing) => { if (playing) frames.push([Math.round(t*24), frame()]); };
          player.play(1.5);
          await new Promise(r=>setTimeout(r,1100));
          player.stop({keepFrame:true});
          player.setProject(null);
          return frames;
        })()""")
        self.assertGreater(len(data), 5, data)
        self.assertLess(data[0][0], 48)
        self.assertGreater(data[-1][0], 48)
        for i, decoded in data:
            expected = i+24 if i < 48 else i-36
            self.assertGreaterEqual(decoded, 0, data)
            self.assertLessEqual(abs(expected-decoded), 3, data)

    def test_dense_preroll_keeps_the_current_decoder(self):
        result = self.js("""(() => {
          const spec = source.spec.compositions.main;
          spec.layers = Array.from({length:96}, (_,i)=>({
            type:"video", assetId:"v", id:String(i), in:i/24, out:(i+1)/24
          })).reverse();
          player.setProject(source, 0);
          const current = player.videos.get("main/0");
          for (let n=0;n<5;n++) player._warmupWindow(0, 4);
          const info = [player.videos.size, !!current && current === player.videos.get("main/0"),
                        player.videos.has("main/1"), player.videos.has("main/95")];
          player.setProject(null);
          return info;
        })()""")
        self.assertLessEqual(result[0], 8)
        self.assertEqual(result[1:], [True, True, False])

    def test_hd_preroll_retires_paused_decoders_and_keeps_visible_layers(self):
        result = self.js("""(() => {
          const main = source.spec.compositions.main;
          main.duration = source.spec.meta.duration = 18;
          main.layers = Array.from({length:36}, (_,i)=>({
            type:"video",assetId:"v",id:String(i),in:i/2,out:(i+1)/2
          }));
          source.assets.v.width = 2520; source.assets.v.height = 1080;
          source.assets.v.proxyUrl = null;
          player.setProject(source, 0);
          const first = player.videos.get("main/0").el;
          let max = 0, ready = true;
          for (let i=0;i<35;i++) {
            const visible = player._warmupWindow(i/2, 4);
            max = Math.max(max,player.videos.size);
            ready &&= visible.length === 1 && player.videos.has("main/"+i) && player.videos.has("main/"+(i+1));
          }
          const before = [max,ready,first.hasAttribute("src"),player.videos.has("main/0")];
          main.layers = main.layers.slice(0,9).map(l=>({...l,in:0,out:4}));
          player.setProject(source,0);
          before.push(player._warmupWindow(0,4).length);
          player.setProject(null);
          return before;
        })()""")
        self.assertLessEqual(result[0], 6)
        self.assertEqual(result[1:], [True, False, False, 9])


class AudioBrowser(StudioBrowser):
    def fixture(self):
        size = dict(width=256, height=128)
        with wave.open(str(self.spec.parent / "test.wav"), "wb") as stream:
            stream.setparams((2, 2, 48000, 0, "NONE", ""))
            samples = np.full((48000 * 40, 2), 8192, dtype="<i2")
            samples[48000 * 9:, 1] = -8192
            stream.writeframes(samples.tobytes())
        track = dict(id="sound", assetId="audio", group="SFX", start=1.25, dur=8.5,
                     mediaStart=6.5, fadeIn=3, fadeOut=1)
        atomic_json(self.spec, dict(schemaVersion="1.0", assets=dict(audio=dict(type="audio", src="test.wav")),
            meta=dict(designCanvas=size, renderCanvas=size, fps=24, duration=10),
            compositions=dict(main=dict(**size, duration=10, layers=[])), audio=dict(tracks=[track])))

    def test_pcm_windows_join_inside_fade_at_different_sample_rates(self):
        for rate in (44100, 48000):
            self.call("Page.navigate", url=self.address + "/api/project?project=demo&test=" + str(rate))
            self.wait(lambda: self.js(f"location.search.endsWith('{rate}') && document.readyState==='complete'"))
            data = self.js("""(async () => {
              const {PreviewAudio} = await import("/static/js/preview-audio.js");
              const project = await fetch("/api/project?project=demo").then(r=>r.json());
              const rate = Number(new URLSearchParams(location.search).get('test'));
              const ctx = new OfflineAudioContext(2, rate * 8, rate);
              Object.defineProperty(ctx, "state", {value:"running"});
              window.AudioContext = class {constructor(){return ctx}};
              const audio = new PreviewAudio();
              const ready = await audio.prepare(project, 2.5);
              audio.play(0, 2.5);
              const result = await ctx.startRendering();
              const left = result.getChannelData(0), right = result.getChannelData(1);
              const paths = performance.getEntriesByType("resource").map(e=>new URL(e.name))
                  .filter(u=>u.pathname.includes("/audio-window/")).map(u=>Number(u.searchParams.get("block")));
              let largest = 0, at = 0;
              for(let i=0;i<left.length;i++){
                const actual = i/rate;
                const expected = .25*Math.max(0, Math.min(1, (1.25+actual)/3, 7.25-actual));
                const diff = Math.abs(left[i]-expected);
                if(diff>largest){largest=diff;at=actual;}
              }
              return {ready,paths:paths.sort(),largest,at,before:right[rate],after:right[2*rate]};
            })()""")
            self.assertTrue(data["ready"], data)
            self.assertEqual(data["paths"], [0, 1])
            self.assertLess(data["largest"], .001, (rate, data))
            self.assertGreater(data["before"], .1)
            self.assertLess(data["after"], -.2)


class RateBrowser(StudioBrowser):
    RATES = [Fraction(24000, 1001), Fraction(30000, 1001), Fraction(60000, 1001), 60, 30, 120, 240]

    def fixture(self):
        size = dict(width=256, height=128)
        shots, assets = [], {}
        for i, fps in enumerate(self.RATES):
            name = f"clip-{i}"
            file = name + (".webm" if fps == 30 else ".mp4")
            _cards(self.spec.parent / file, rate=fps, count=72)
            shots.append(dict(id=name, type="video", assetId=name, **{"in": i, "out": i+1}))
            assets[name] = dict(type="video", src=file)
        for phase in (2, 3):
            name = f"cadence-{phase}"
            video = clock_cards(self.spec.parent / (name + ".mp4"), 49, phase=phase)
            assets[name] = dict(type="video", src=video.name, fps=60, duration=2.01667)
            for speed in (1, -1):
                i = len(shots)
                shots.append(dict(id=name + str(speed), type="video", assetId=name,
                                  playbackRate=speed, **{"in": i, "out": i+1}))
        atomic_json(self.spec, dict(schemaVersion="1.0", assets=assets,
            meta=dict(designCanvas=size, renderCanvas=size, fps=60, duration=len(shots)),
            compositions=dict(main=dict(**size, duration=len(shots), layers=shots))))

    def test_fractional_and_webm_clocks(self):
        self.call("Page.navigate", url=self.address + "/api/project?project=demo")
        self.wait(lambda: self.js("location.pathname==='/api/project' && document.readyState==='complete'"))
        results = self.js("""(async () => {
          const {GPUPlayer} = await import("/static/js/gpu_player.js");
          const source = await fetch("/api/project?project=demo").then(r=>r.json());
          const player = new GPUPlayer(document.createElement("canvas"), {});
          const errors = [];
          player.setProject(source);
          for (const layer of source.spec.compositions.main.layers) {
            const asset = source.assets[layer.assetId], fps = asset.fps;
            if (layer.assetId.startsWith("cadence") && (fps !== 24 || asset.duration !== 49/24
                || asset.cadence24 !== Number(layer.assetId.at(-1)))) errors.push([layer.id,asset]);
            for (const n of [2,5,8,14,17,20,9,3,11,22,13,6,7,8,9]) {
              const t = layer.in + n / fps;
              player.seek(t, false);
              const entry = player.videos.get("main/"+layer.id);
              const deadline=performance.now()+2000;
              while ((entry.el.readyState<2 || entry.seeking || entry.el.seeking || entry.pendingTime!==null)
                     && !entry.el.error && performance.now()<deadline) await new Promise(r=>requestAnimationFrame(r));
              player.renderFrame(t);
              const w=player.canvas.width, row=player.ctx.getImageData(0,4,w,1).data;
              let bits=0;
              for(let j=0;j<8;j++) if (row[4*Math.floor(w*(j+.5)/8)]>127) bits|=(1<<j);
              const expected = layer.playbackRate < 0 ? 48 - n : n;
              if (bits-1 !== expected) errors.push([layer.id,fps,expected,bits-1,entry.el.currentTime]);
            }
          }
          player.setProject(null);
          return errors;
        })()""")
        self.assertEqual(results, [])


class TimedStillBrowser(StudioBrowser):
    def fixture(self):
        size = dict(width=128, height=96)
        Image.new("RGB", (128, 96), (224, 16, 16)).save(self.spec.parent / "red.png")
        (self.spec.parent / "green.cube").write_text("LUT_3D_SIZE 2\n" + "0 1 0\n" * 8, encoding="utf-8")
        layer = dict(type="image", id="photo", assetId="red", effects=[dict(type="drop_shadow", blur=2)])
        atomic_json(self.spec, dict(schemaVersion="1.0", assets=dict(red=dict(type="image", src="red.png")),
            meta=dict(designCanvas=size, renderCanvas=size, fps=24, duration=3),
            adjustments=[dict(id="look", kind="lut", start=1, end=2, lut="green.cube")],
            compositions=dict(main=dict(**size, duration=3, layers=[layer]))))

    def test_effect_image_uses_current_look_on_both_sides_of_cut(self):
        self.call("Page.navigate", url=self.address + "/api/project?project=demo")
        self.wait(lambda: self.js("location.pathname==='/api/project' && document.readyState==='complete'"))
        pixels = self.js("""(async () => {
          const {GPUPlayer} = await import("/static/js/gpu_player.js");
          const source = await fetch("/api/project?project=demo").then(r=>r.json());
          const player = new GPUPlayer(document.createElement("canvas"), {});
          const layer = source.spec.compositions.main.layers[0], result = [];
          player.setProject(source);
          for (const time of [0,1,2,1.5,.99,2.5]) {
            const sprite = player._getSprite("main",layer,time);
            await sprite.promise;
            if (!sprite.bitmap) throw Error("no sprite at " + time);
            player.seek(time,false);
            result.push([...player.ctx.getImageData(16,16,1,1).data]);
          }
          player.setProject(null);
          return result;
        })()""")
        self.assertEqual([g > r for r, g, *_ in pixels], [False, True, False, True, False, False], pixels)
