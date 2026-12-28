"""Browser-level export options and real local output from a disposable synthetic timeline."""

import json
import xml.etree.ElementTree as ET

from motionforge.io import atomic_json
from py_aep import parse
from scripts.test_three_studio import StudioBrowser


class MovieBrowser(StudioBrowser):
    def fixture(self):
        from scripts.clock_cards import clock_cards
        size = dict(width=160, height=96)
        clock_cards(self.spec.parent / "镜头.mp4", 144, gop=144)
        atomic_json(self.spec, dict(schemaVersion="1.0",
            meta=dict(title="带编号的成片", designCanvas=size, renderCanvas=size, fps=24, duration=6),
            assets=dict(v=dict(type="video", src="镜头.mp4")),
            compositions=dict(main=dict(**size, duration=6, layers=[dict(type="video", assetId="v", id="shot")]))))

    def test_mp4_delivery_in_player_has_frame_accurate_arrow_navigation_and_ranges(self):
        self.call("Emulation.setDeviceMetricsOverride", width=1280, height=720, mobile=False, deviceScaleFactor=1)
        self.call("Page.navigate", url=self.address + "/export?project=demo")
        self.wait(lambda: self.js("document.querySelector('#export')?.disabled === false"))
        self.assertTrue(self.js("document.querySelector('#export-aep').getBoundingClientRect().bottom<=innerHeight"))
        self.js("document.querySelector('#export-aep').click()")
        self.assertTrue(self.js("document.querySelector('#bundle-dialog').open"))
        self.assertEqual(self.js("document.querySelector('#bundle-format').value"), "aep")
        self.assertEqual(self.js("document.querySelector('#export-engine').value"), "direct")
        self.assertIn("视频层 1", self.js("document.querySelector('#ae-detail').textContent"))
        self.js("document.querySelector('#bundle-cancel').click()")
        self.assertFalse((self.spec.parent.parent / "04-deliver" / "after-effects").exists())
        self.js("""window.byId=id=>document.getElementById(id);
          byId('format').value='mp4';byId('format').dispatchEvent(new Event('change'));
          byId('export-bitrate').value='10';byId('export-bitrate').dispatchEvent(new Event('change'))""")
        self.assertIn("7.5 MB", self.js("byId('movie-estimate').textContent"))
        self.assertTrue(self.js("byId('neural-options').hidden"))
        self.js("byId('export').click()")
        self.wait(lambda: self.js("!byId('export').disabled"))
        self.assertIn("质检通过", self.js("byId('export-message').textContent"))
        self.js("""document.querySelector('button.export-name').click();
          window.dialog=byId('movie-preview'); window.v=dialog.querySelector('video');
          window.number=()=>{
            const context=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
            context.drawImage(v,0,0);
            let n=0;
            for(let i=0;i<8;i++) if(context.getImageData(i*20+10,46,1,1).data[0]>100)n+=1<<i;
            return n;
          }""")
        self.wait(lambda: self.js("v.readyState>=2 || !!v.error"))
        self.assertTrue(self.js("dialog.open && !v.error && !v.hidden && v.controls"))
        self.assertEqual(self.js("""(async()=>{
          const res=await fetch(v.src,{headers:{Range:'bytes=100-199'}});
          return [res.status,(await res.arrayBuffer()).byteLength]
        })()"""), [206, 100])
        for key, expected in (("End", 144), ("ArrowLeft", 143), ("Home", 1), ("ArrowRight", 2)):
            self.js("dialog.dispatchEvent(new KeyboardEvent('keydown',{key:'"+key+"'}))")
            self.wait(lambda: self.js("!v.seeking && v.readyState >= 2"))
            self.assertEqual(self.js("number()"), expected)
            self.assertIn(str(expected) + " / 144", self.js("byId('movie-position').textContent"))
        self.js("byId('movie-close').click()")
        self.wait(lambda: self.js("!dialog.open && !v.hasAttribute('src')"))


class RangeBrowser(StudioBrowser):
    def fixture(self):
        import wave
        MovieBrowser.fixture(self)
        with wave.open(str(self.spec.parent/"test.wav"), "wb") as f:
            f.setparams((1,2,48000,0,"NONE",""))
            f.writeframes(bytes(6*48000*2))
        doc = json.loads(self.spec.read_text(encoding="utf-8"))
        doc["assets"]["sound"] = dict(type="audio", src="test.wav")
        doc["audio"] = dict(tracks=[dict(id="test", group="SFX", assetId="sound", dur=6)])
        doc["compositions"]["main"]["layers"].append(dict(
            type="video", assetId="v", id="detail", name="叠加画面", **{"in":2,"out":4}, mediaStart=2))
        doc["adjustments"] = [dict(id="fx", kind="neural", enabled=False, start=0, end=6, settings={})]
        atomic_json(self.spec, doc)

    def test_legacy_service_cannot_silently_export_the_wrong_range(self):
        self.call("Page.enable")
        self.call("Page.addScriptToEvaluateOnNewDocument", source="""
          const fetchLive = window.fetch;
          window.fetch = async (...args) => {
            const response = await fetchLive(...args);
            if (!response.url.includes('/api/exports/options')) return response;
            const data = await response.json();
            delete data.movieOptions;
            return Response.json(data);
          }""")
        self.call("Page.navigate", url=self.address+"/export?project=demo&rangeLayer=detail")
        self.wait(lambda:self.js("document.querySelector('#export')?.disabled===false"))
        self.assertEqual(self.js("""[document.getElementById('older-service').hidden,
          document.getElementById('movie-range').disabled,
          document.getElementById('movie-range').value,
          document.getElementById('movie-mute').checked,
          document.getElementById('alpha-options').hidden]"""), [False, True, "full", False, True])

    def test_history_can_create_a_silent_copy_of_the_delivered_range_after_editing(self):
        import av
        from pathlib import Path

        def latest():
            return self.js("fetch('/api/export/latest?project=demo').then(r=>r.json()).then(r=>r.job)")

        def video(path, audio):
            with av.open(path) as media:
                self.assertEqual(bool(media.streams.audio), audio)
                return [bytes(p) for p in media.demux(video=0) if p.size]

        self.call("Page.navigate", url=self.address+"/export?project=demo")
        self.wait(lambda:self.js("document.querySelector('#export')?.disabled===false"))
        self.js("""window.get=id=>document.getElementById(id);
            get('movie-range').value='layer:detail';
            get('movie-range').dispatchEvent(new Event('change'));
            get('export').click()""")
        self.wait(lambda:self.js("!get('export').disabled && !!document.querySelector('button.export-name')"))
        original = latest()["render"]["output"]
        packets = video(original, True)
        self.assertEqual(len(packets), 48)
        doc = json.loads(self.spec.read_text(encoding="utf-8"))
        doc["compositions"]["main"]["layers"] = [dict(id="new", type="solid", fill="#aa0000")]
        atomic_json(self.spec, doc)
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=640, deviceScaleFactor=1, mobile=False)
        self.js("document.querySelector('button.export-name').click()")
        self.wait(lambda:self.js("!!document.querySelector('#movie-preview .silent-copy')"))
        self.assertEqual(self.js("document.querySelector('#movie-preview .silent-copy').textContent"), "另存无声版")
        self.assertTrue(self.js("get('movie-preview').scrollWidth<=innerWidth"))
        self.js("document.querySelector('#movie-preview .silent-copy').click()")
        self.wait(lambda:self.js("!get('export').disabled && document.querySelectorAll('button.export-name').length===2"))
        state = latest()
        self.assertEqual(state["copyMode"], "mute")
        self.assertEqual(state["status"], "done")
        self.assertTrue(Path(state["render"]["output"]).stem.endswith("-无声"))
        self.assertEqual(packets, video(state["render"]["output"], False))
        self.assertEqual(packets, video(original, True))

    def test_clean_mp4_excludes_nested_titles_and_selected_graphics_once(self):
        import av
        import numpy as np

        doc = json.loads(self.spec.read_text(encoding="utf-8"))
        doc["fonts"] = {"ui": dict(family="Arial")}
        title = dict(id="title", type="text", text="TEST", fontId="ui", fontSize=40)
        doc["compositions"]["subtitle"] = dict(width=160, height=96, duration=6, layers=[
            dict(id="matte", type="solid", fill="#aa0000", name="色块"), title])
        doc["compositions"]["main"]["layers"].extend([
            dict(id="sub", type="precomp", compId="subtitle"), title])
        atomic_json(self.spec, doc)
        original = self.spec.read_bytes()
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=640, deviceScaleFactor=1, mobile=False)
        self.call("Page.navigate", url=self.address+"/export?project=demo")
        self.wait(lambda:self.js("document.querySelector('#export')?.disabled===false"))
        self.js("""window.get=id=>document.getElementById(id);
            get('movie-range').value='layer:detail';
            get('movie-range').dispatchEvent(new Event('change'));
            get('movie-mute').click(); get('alpha-summary').click()""")
        self.wait(lambda:self.js("get('alpha-layers').childElementCount===6"))
        self.js("get('hide-text').click()")
        self.assertIn("隐藏 2 层文字", self.js("get('alpha-summary').textContent"))
        self.assertTrue(self.js("get('output-name').value.endsWith('F48-95-无文字层-无声')"))
        self.js("get('hide-text').click()")
        self.assertTrue(self.js("get('alpha-reset').disabled"))
        self.js("""get('hide-text').click();
            [...get('alpha-layers').children].find(label=>label.title.endsWith(' · matte')).click()""")
        self.assertTrue(self.js("document.documentElement.scrollWidth<=innerWidth"))
        self.assertTrue(self.js("get('output-name').value.endsWith('F48-95-选层-无声')"))
        self.js("get('export').click()")
        self.wait(lambda:self.js("!get('export').disabled"))
        self.assertTrue(self.js("get('alpha-reset').disabled && !get('alpha-layers').querySelector(':checked')"))
        state = self.js("fetch('/api/export/latest?project=demo').then(r=>r.json()).then(r=>r.job)")
        self.assertEqual(state["status"], "done", state.get("error"))
        self.assertFalse(state["render"]["audio"])
        with av.open(state["render"]["output"]) as media:
            frames = [int((f.to_ndarray(format="rgb24")[46, 10::20, 0] > 100) @ (1 << np.arange(8))) - 1
                      for f in media.decode(video=0)]
        self.assertEqual(frames, list(range(48, 96)))
        self.assertEqual(original, self.spec.read_bytes())

    def test_refresh_follows_shot_or_requires_selection_without_falling_back_to_full(self):
        self.call("Page.navigate", url=self.address+"/export?project=demo")
        self.wait(lambda:self.js("document.querySelector('#export')?.disabled===false"))
        self.js("""window.get=id=>document.getElementById(id);
          const select = get("movie-range");
          select.value="layer:detail";select.dispatchEvent(new Event("change"));
          get("movie-mute").click()""")
        data = json.loads(self.spec.read_text(encoding="utf-8"))
        layers = data["compositions"]["main"]["layers"]

        def refresh():
            atomic_json(self.spec, data)
            self.js("get('export').click()")
            self.wait(lambda:self.js("!get('export').disabled"))
            self.assertIn("已载入最新", self.js("get('export-message').textContent"))
            return self.js("""[get("movie-range").value, get("movie-first").value,
                       get("movie-last").value, get("movie-mute").checked, get("export-options-form").checkValidity()]""")

        layers[-1]["in"] = 2.5
        self.assertEqual(refresh(), ["layer:detail", "60", "95", True, True])
        self.assertIn("-F60-95-无声", self.js("get('output-name').value"))
        layers.pop()
        self.assertEqual(refresh(), ["custom", "", "", True, False])
        self.js("""get('movie-first').value=12;get('movie-last').value=23;
                   get('movie-last').dispatchEvent(new Event('input'))""")
        data["meta"]["title"] = "更新的片名"
        self.assertEqual(refresh(), ["custom", "12", "23", True, True])
        data["meta"]["fps"] = 30
        self.assertEqual(refresh(), ["custom", "", "", True, False])
        self.assertFalse(list((self.spec.parent.parent/"04-deliver").glob("*.mp4")))

    def test_range_label_guards_and_temporary_audio_switch(self):
        self.call("Page.navigate", url=self.address+"/export?project=demo&t=2.5&rangeLayer=detail")
        self.wait(lambda:self.js("document.querySelector('#export')?.disabled===false"))
        self.js("""window.get=id=>document.getElementById(id);
          window.choose = (id,v,event="change")=>{get(id).value=v;get(id).dispatchEvent(new Event(event,{bubbles:true}))}""")
        self.assertEqual(self.js("get('movie-range').value"), "full")
        self.js("choose('movie-range','layer:detail')")
        self.assertEqual(self.js("[get('movie-first').value,get('movie-last').value]"), ["48","95"])
        self.assertIn("48 帧", self.js("get('range-info').textContent"))
        self.js("choose('export-fps','30');get('movie-mute').click()")
        self.assertIn("60 帧", self.js("get('range-info').textContent"))
        self.assertTrue(self.js("get('output-name').value.endsWith('F48-95-无声')"))
        for width, height in ((1280,720),(360,640),(800,600)):
            self.call("Emulation.setDeviceMetricsOverride",width=width,height=height,deviceScaleFactor=1,mobile=False)
            self.assertTrue(self.js("""document.documentElement.scrollWidth<=innerWidth &&
                 get('export').getBoundingClientRect().bottom<=innerHeight"""), width)
        self.js("choose('movie-last','45','input')")
        self.assertFalse(self.js("get('export-options-form').checkValidity()"))
        self.js("get('output-name').value='单段测试';choose('movie-last','71','input')")
        self.assertEqual(self.js("get('movie-range').value"), "custom")
        self.assertEqual(self.js("get('output-name').value"), "单段测试")
        self.js("get('export').click()")
        self.wait(lambda:self.js("!get('export').disabled"))
        self.assertIn("质检通过", self.js("get('export-message').textContent"))
        self.assertEqual(self.js("""fetch('/api/export/latest?project=demo').then(r=>r.json()).then(({job})=>
                  [job.render.frames,job.render.audio,job.verification.timeline.start])"""), [30,False,2])
        self.call("Page.reload")
        self.wait(lambda:self.js("""document.querySelector('#movie-range')?.value==='full' &&
          document.querySelector('#export')?.disabled===false && !document.querySelector('#movie-mute').checked"""))


class ExportBrowser(StudioBrowser):
    def fixture(self):
        size = dict(width=320, height=180)
        atomic_json(self.spec, dict(schemaVersion="1.0",
            meta=dict(title="小样", designCanvas=size, renderCanvas=size, fps=24, duration=1),
            adjustments=[dict(id="denoise", kind="neural", start=0, end=1, settings={})],
            compositions=dict(main=dict(**size, duration=1, layers=[
                dict(type="solid", id="plate", fill="#407F90"),
                dict(type="shape", id="line", path="M 10 10 L 100 10 L 100 80 Z", fill="#FF00FF")]))))

    def test_history_offers_a_separate_seekable_copy_only_for_old_exports(self):
        from tests.test_seek_copy import sample
        self._check_copy(sample, "另存易拖动版")

    def test_history_offers_explicit_clock_alignment_for_confirmed_cadence_only(self):
        from scripts.clock_cards import clock_cards
        self._check_copy(lambda path: clock_cards(path, 145, phase=3, gop=240), "另存 24 帧易拖动版")

    def _check_copy(self, sample, label):
        folder = self.spec.parent.parent / "04-deliver"
        folder.mkdir(exist_ok=True)
        old = folder / "旧影片.mp4"
        sample(old)
        original = old.read_bytes()
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=720, mobile=False, deviceScaleFactor=1)
        self.call("Page.navigate", url=self.address + "/export?project=demo")
        self.wait(lambda: self.js("!!document.querySelector('.export-inspect')"))
        self.js("document.querySelector('button.export-name').click()")
        self.wait(lambda: self.js("!!document.querySelector('#movie-preview .seek-copy')"))
        self.assertEqual(self.js("document.querySelector('#movie-preview .seek-copy').textContent"), label)
        self.assertTrue(self.js("document.getElementById('movie-preview').scrollWidth<=innerWidth"))
        self.js("document.getElementById('movie-close').click()")
        self.wait(lambda: self.js("!document.querySelector('#movie-preview .seek-copy')"))
        self.js("document.querySelector('.export-inspect').click()")
        self.wait(lambda: self.js("document.querySelector('.seek-copy')?.disabled === false"))
        self.assertEqual(self.js("document.querySelector('.seek-copy').textContent"), label)
        self.assertIn("重编码", self.js("document.querySelector('.video-facts').textContent"))
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.assertEqual(list(folder.glob("*.mp4")), [old])
        self.js("document.querySelector('.seek-copy').click()")
        self.wait(lambda: self.js("document.querySelectorAll('.export-inspect').length===2"))
        self.assertIn("副本已校验", self.js("document.getElementById('export-message').textContent"))
        self.js("document.querySelector('.export-inspect').click()")
        self.wait(lambda: self.js("document.querySelector('.video-facts').textContent.includes('索引已前置')"))
        self.assertFalse(self.js("!!document.querySelector('.export-item .seek-copy')"))
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.assertEqual(old.read_bytes(), original)
        self.assertTrue((folder / "旧影片-易拖动.verify.json").is_file())

    def test_stale_options_refresh_and_destructive_engine_is_never_sticky(self):
        data = json.loads(self.spec.read_text(encoding="utf-8"))
        data.pop("adjustments")
        atomic_json(self.spec, data)
        self.call("Page.enable")
        self.call("Page.addScriptToEvaluateOnNewDocument", source="""
          localStorage.setItem("motionforge.exportOptions", JSON.stringify({
            bundleFormat:"aep", aep:{engine:"compat",fps:25}
          }));
          window.$id = id => document.getElementById(id);
        """)
        self.call("Page.navigate", url=self.address + "/export?project=demo")
        self.wait(lambda: self.js("document.querySelector('#pack-bundle')?.disabled === false"))
        self.js("$id('output-name').value='分层小样'; $id('pack-bundle').click()")
        self.assertEqual(self.js("$id('export-engine').value"), "direct")
        self.assertEqual(self.js("$id('aep-fps').value"), "25")
        data["compositions"]["main"]["layers"].append(dict(type="solid", id="bar", width=40, height=12))
        atomic_json(self.spec, data)
        self.js("$id('bundle-ok').click()")
        self.wait(lambda: self.js("!$id('pack-bundle').disabled"))
        self.assertIn("已载入最新", self.js("$id('export-message').textContent"))
        self.assertEqual(self.js("$id('output-name').value"), "分层小样")
        dest = self.spec.parent.parent / "04-deliver"
        self.assertFalse(list(dest.rglob("*.aep")))
        self.js("$id('pack-bundle').click(); $id('bundle-ok').click()")
        self.wait(lambda: self.js("!$id('pack-bundle').disabled"))
        self.assertIn("3 个原生图层", self.js("$id('export-message').textContent"))
        aep, = dest.rglob("*.aep")
        self.assertEqual(aep.stem, "分层小样")
        main, = parse(aep).project.compositions
        self.assertEqual({l.name for l in main.layers if l.name in {"plate", "bar", "line"}},
                         {"plate", "bar", "line"})
        self.assertEqual([layer.name for layer in main.shape_layers], ["line"])
        self.js("""$id('pack-bundle').click();
            $id('export-engine').value='compat'; $id('export-engine').dispatchEvent(new Event('change'));
            $id('bundle-ok').click()""")
        self.wait(lambda: self.js("!$id('pack-bundle').disabled"))
        reports = [json.loads(p.read_text(encoding="utf-8")) for p in dest.rglob("export-report.json")]
        self.assertEqual(sorted(report["engine"] for report in reports), ["compat", "direct"])
        self.js("$id('pack-bundle').click()")
        self.assertEqual(self.js("$id('export-engine').value"), "direct")
        self.assertEqual(json.loads(self.spec.read_text(encoding="utf-8")), data)

    def test_transparent_prores_has_checkerboard_and_scrubs_without_a_transcode(self):
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=640, mobile=False, deviceScaleFactor=1)
        self.call("Page.navigate", url=self.address + "/export?project=demo")
        self.wait(lambda: self.js("document.querySelector('#export')?.disabled === false"))
        self.js("""window.byId=id=>document.getElementById(id);
          byId('format').value='mov'; byId('format').dispatchEvent(new Event('change'));
          byId('export-neural').click(); byId('alpha-summary').click()""")
        self.wait(lambda: self.js("document.querySelectorAll('#alpha-layers input').length===2"))
        self.js("document.querySelector('#alpha-layers input').click(); byId('export').click()")
        self.wait(lambda: self.js("!byId('export').disabled"))
        self.assertIn("质检通过", self.js("byId('export-message').textContent"))
        self.js("""document.querySelector('button.export-name').click();
          window.dialog=byId('movie-preview');window.picture=dialog.querySelector('img');
          window.slider=dialog.querySelector('input')""")
        self.wait(lambda: self.js("picture.naturalWidth || !dialog.querySelector('p').textContent.includes('正在读取')"))
        self.assertTrue(self.js("dialog.open && !picture.hidden && !slider.hidden && slider.max==='23'"))
        self.assertTrue(self.js("dialog.scrollWidth<=dialog.clientWidth && dialog.getBoundingClientRect().right<=innerWidth"))
        self.assertEqual(self.js("""(()=>{
          const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
          ctx.drawImage(picture,0,0);
          return [ctx.getImageData(5,5,1,1).data[3],ctx.getImageData(80,27,1,1).data[3]];
        })()"""), [0, 255])
        self.js("""window.first=picture.src;
          for(let i=1;i<24;i++){slider.value=i;slider.dispatchEvent(new Event('input'))}""")
        self.wait(lambda: self.js("picture.src!==first && picture.complete && picture.naturalWidth===320"))
        self.assertTrue(self.js("byId('movie-next').disabled && byId('movie-position').textContent.includes('24 / 24')"))
        self.js("byId('movie-close').click()")
        self.wait(lambda: self.js("!picture.hasAttribute('src')"))
        self.assertEqual(len(list((self.spec.parent.parent / "04-deliver").glob("*.*"))), 2)

    def test_alpha_export_hides_one_plate_without_overwriting_the_project(self):
        original = self.spec.read_bytes()
        self.call("Page.enable")
        self.call("Page.navigate", url=self.address + "/export?project=demo")
        self.wait(lambda: self.js("document.querySelector('#export')?.disabled === false"))
        self.js("""window.$id = id => document.getElementById(id);
        $id('format').value='webm'; $id('format').dispatchEvent(new Event('change'));
        $id('export-neural').click(); $id('alpha-summary').click()""")
        self.wait(lambda: self.js("document.querySelectorAll('#alpha-layers input').length === 2"))
        self.js("document.querySelector('#alpha-layers input').click()")
        self.assertIn("隐藏 1 层", self.js("$id('alpha-summary').textContent"))
        self.js("$id('export').click()")
        self.wait(lambda: self.js("!$id('export').disabled"))
        self.assertIn("质检通过", self.js("$id('export-message').textContent"))
        folder = self.spec.parent.parent / "04-deliver"
        movie, = folder.glob("*.webm")
        self.js("document.querySelector('button.export-name').click()")
        self.wait(lambda: self.js("document.querySelector('#movie-preview video').readyState>=2"))
        self.assertTrue(self.js("!document.querySelector('#movie-preview video').hidden"))
        self.js("$id('movie-close').click()")
        self.wait(lambda: self.js("!document.querySelector('#movie-preview video').hasAttribute('src')"))
        result = json.loads(movie.with_suffix(".verify.json").read_text(encoding="utf-8"))
        self.assertEqual(result["alpha"]["framesWithTransparency"], 24)
        self.assertEqual(result["alpha"]["max"], 255)
        self.assertTrue(self.js("$id('alpha-reset').disabled"))
        self.assertEqual(self.spec.read_bytes(), original)
        self.wait(lambda: self.js("!!document.querySelector('.export-delete')"))
        self.assertIn("质检通过", self.js("document.querySelector('.export-inspect').textContent"))
        self.js("document.querySelector('.export-inspect').click()")
        self.wait(lambda: self.js("document.querySelector('.video-facts').textContent.includes('关键帧')"))
        self.assertIn("24 帧", self.js("document.querySelector('.video-facts').textContent"))
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=720, mobile=False, deviceScaleFactor=1)
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.assertTrue(self.js("document.querySelector('.export-delete').getBoundingClientRect().right <= innerWidth"))
        self.js("document.querySelector('.export-delete').click(); $id('confirm-ok').click()")
        self.wait(lambda: self.js("!$id('undo-delete').hidden"))
        self.assertFalse(movie.exists())
        self.assertFalse(movie.with_suffix(".verify.json").exists())
        self.js("$id('undo-delete').click()")
        self.wait(lambda: self.js("$id('undo-delete').hidden"))
        self.assertTrue(movie.is_file())
        self.assertEqual(json.loads(movie.with_suffix(".verify.json").read_text(encoding="utf-8")), result)

    def test_originals_copy_is_opt_in_and_switching_formats_resets_it(self):
        original = self.spec.read_bytes()
        self.call("Page.enable")
        self.call("Page.addScriptToEvaluateOnNewDocument", source="""
          localStorage.setItem("motionforge.exportOptions",JSON.stringify({
            bundleFormat:"aep", aep:{engine:"compat"}
          }));
        """)
        self.call("Page.navigate", url=self.address + "/export?project=demo")
        self.wait(lambda: self.js("document.querySelector('#pack-bundle')?.disabled === false"))
        self.js("window.$id = id=>document.getElementById(id); $id('pack-bundle').click()")
        self.assertEqual(self.js("$id('bundle-format').value"), "aep",
                         self.js("localStorage.getItem('motionforge.exportOptions')"))
        self.assertEqual(self.js("$id('export-engine').value"), "direct")
        self.assertIn("形状层", self.js("$id('ae-detail').textContent"))
        self.js("""window.choose = name=>{
          $id('bundle-format-trigger').click();
          [...$id("bundle-format-menu").querySelectorAll("button")].find(b=>b.textContent.includes(name)).click();
        };
        choose("剪映")""")
        self.assertTrue(self.js("!$id('native-block').hidden && $id('bundle-ok').disabled"))
        self.js("$id('originals-only').click()")
        self.assertFalse(self.js("$id('bundle-ok').disabled"))
        self.js("choose('Premiere')")
        self.assertTrue(self.js("!$id('originals-only').checked && $id('bundle-ok').disabled"))
        self.js("$id('originals-only').click(); $id('bundle-ok').click()")
        self.wait(lambda: self.js("!$id('pack-bundle').disabled"))
        message = self.js("$id('export-message').textContent")
        self.assertIn("已附 DLSS 参数", message)
        self.assertIn("Pr XML", message)
        output, = (self.spec.parent.parent / "04-deliver").glob("*.xml")
        self.assertEqual(len(ET.parse(output).findall(".//clipitem")), 2)
        settings, = output.parent.rglob("neural-settings.json")
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["adjustments"][0]["id"], "denoise")
        self.assertEqual(self.spec.read_bytes(), original)
        self.js("$id('pack-bundle').click()")
        self.assertTrue(self.js("!$id('originals-only').checked && $id('bundle-ok').disabled"))
