"""Opt-in UI checks with a disposable server, browser and synthetic project.

Run python -m unittest scripts.test_finishing_ui. No connector, Codex thread,
generation, export or user profile is used.
"""
import contextlib
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from motionforge.io import atomic_json, read_spec
from motionforge.studio import finishing, local_apps, review_thread, server
from scripts.studio_acceptance import Browser, check_workspace_header, controls_server, read_url, until
from scripts.test_studio_animation import BROWSER

ROOT = Path(__file__).resolve().parents[1]
WIDTHS = (1440, 1280, 1100, 1080, 1031, 1024, 981, 941, 940, 876, 875, 820, 691, 690, 680,
          626, 625, 621, 620, 546, 545, 391, 390, 375, 320)


@unittest.skipUnless(BROWSER, "Chrome/Chromium unavailable")
class FinishingUI(unittest.TestCase):
    @contextlib.contextmanager
    def studio(self, *, video=False):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        with contextlib.ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True))
            folder = Path(tmp).resolve()
            spec = folder / "tasks/shore/project/spec.json"
            doc = read_spec(ROOT / "tasks/_template/project/spec.json")
            doc["compositions"]["main"]["layers"] = [
                dict(id="title", name="合成标题", type="solid", fill="#124444", **{"in":0, "out":1})]
            if video:
                import av
                import numpy as np

                spec.parent.mkdir(parents=True)
                fps = int(doc["meta"]["fps"])
                for index, key in enumerate(("original", "candidate")):
                    with av.open(str(spec.parent / (key + ".mp4")), "w") as output:
                        stream = output.add_stream("libx264", rate=fps)
                        stream.width, stream.height = 32, 18
                        frame = np.full((18,32,3), 64 + index*100, dtype=np.uint8)
                        for _ in range(fps):
                            output.mux(stream.encode(av.VideoFrame.from_ndarray(frame, format="rgb24")))
                        output.mux(stream.encode())
                    doc.setdefault("assets", {})[key] = dict(type="video", src=key+".mp4", fps=fps, duration=1)
                doc["compositions"]["main"]["layers"].append(dict(
                    id="second", type="video", assetId="original", **{"in":0,"out":1}))
            atomic_json(spec, doc)
            initial = spec.read_bytes()
            stack.enter_context(patch.object(local_apps, "APP_DIR", folder / "apps"))
            stack.enter_context(patch.object(server.APISettings, "read", return_value={"pool":[]}))
            stack.enter_context(patch.object(server.codex_queue, "CodexQueue", autospec=True))
            queue = stack.enter_context(patch.object(server.review_rounds, "queue_receipt",
                return_value={"queued": True}))
            review_thread.set_binding(spec.parents[2], "shore", "00000000-0000-0000-0000-000000000012")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port = sock.getsockname()[1]
            stack.enter_context(controls_server(spec, port))
            url = f"http://127.0.0.1:{port}"
            profile = folder / "browser"
            process = subprocess.Popen([
                BROWSER, "--headless=new", "--remote-debugging-port=0", "--no-first-run",
                "--disable-background-networking", "--disable-gpu", f"--user-data-dir={profile}", "about:blank",
            ], encoding="utf-8", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env={**os.environ, "TMP":tmp, "TEMP":tmp})
            stack.callback(process.wait, 10)
            stack.callback(process.terminate)
            cdp = until(lambda: (profile / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0])
            tabs = read_url(f"http://127.0.0.1:{cdp}/json/list")
            ws = next(tab["webSocketDebuggerUrl"] for tab in tabs if tab["type"] == "page")
            with connect(ws, max_size=16_000_000, proxy=None) as connection:
                b = Browser(connection)
                b.cdp("Runtime.enable")
                b.cdp("Page.enable")
                b.cdp("Page.addScriptToEvaluateOnNewDocument", source="""
                    window.q=s=>document.querySelector(s);
                    window.control=text=>[...document.querySelectorAll('#mcp-workspace button')]
                        .find(el=>el.textContent===text);
                    window.submissions=[];
                    const fetchData=window.fetch;
                    window.fetch=async (path,options)=>{
                        if (path.startsWith('/api/export?') && options?.method==='POST') {
                            submissions.push(JSON.parse(options.body));
                            return Response.json({detail:"Intercepted by UI test"},{status:422});
                        }
                        const response=await fetchData(path,options);
                        if (path.startsWith('/api/exports/options') && location.search.includes('old=1')) {
                            const info=await response.json();
                            delete info.lightJianying;
                            delete info.aeLegacyAllowed;
                            return Response.json(info);
                        }
                        return response;
                    };
                """)
                try:
                    yield b, url, spec, queue
                    self.assertFalse(b.errors, b.errors)
                    self.assertEqual(spec.read_bytes(), initial)
                finally:
                    with contextlib.suppress(ConnectionClosed):
                        b.cdp("Browser.close")
            process.wait(15)

    def test_review_send_requires_a_healthy_recipient(self):
        with self.studio() as (b, url, spec, _), patch.object(review_thread, "queue_message") as queue:
            tasks = spec.parents[2]
            thread = review_thread.bound_thread(tasks, "shore")
            review_thread.set_binding(tasks, "shore", None)
            store = server.ProjectStore(spec)
            server.review.review(store, tasks, "shore", server.review.Change(
                revision=0, fingerprint=store.digest(), action="add", id="review01", frame=0, text="测试意见"))
            b.cdp("Page.navigate", url=url + "/?project=shore&review=1")
            b.wait("q('#review-copy')?.disabled === false")
            for width in (1440, 390):
                b.cdp("Emulation.setDeviceMetricsOverride", width=width, height=740, deviceScaleFactor=1, mobile=False)
                self.assertTrue(b.js("q('#review-send').disabled && !q('#review-paste').disabled"))
                b.js("q('#review-send').click()")

            def refresh(target, status):
                review_thread.set_binding(tasks, "shore", target)
                b.js("q('#review-refresh').click()")
                b.wait(f"q('.review-header [data-agent-connect]').dataset.health === '{status}'")

            check = server.codex_queue.CodexQueue.return_value.check_thread
            check.side_effect = OSError("offline")
            refresh(thread, "offline")
            self.assertTrue(b.js("q('#review-send').disabled && !q('#review-copy').disabled"))
            refresh(None, "none")
            check.side_effect = None
            refresh(thread, "ready")
            b.wait("!q('#review-send').disabled")
            b.js("q('#review-list input[type=checkbox]').click()")
            self.assertTrue(b.js("q('#review-send').disabled"))
            b.js("q('#review-list input[type=checkbox]').click()")
            refresh(None, "none")
            self.assertTrue(b.js("q('#review-send').disabled"))
            refresh(thread, "ready")
            check.side_effect = OSError("offline")
            b.js("q('#review-send').click()")
            b.wait("q('.review-header [data-agent-connect]').dataset.health === 'offline'")
            self.assertTrue(b.js("q('#review-send').disabled && !q('#review-copy').disabled"))
            self.assertEqual(server.review.review(store, tasks, "shore")["rounds"], [])
            queue.assert_not_called()
            check.side_effect = None
            refresh(thread, "ready")
            b.js("q('#review-send').click()")
            until(lambda: queue.called)
            queue.assert_called_once()

    def test_workspaces(self):
        with self.studio() as (b, url, spec, queue):
            def resize(width):
                b.cdp("Emulation.setDeviceMetricsOverride", width=width, height=740, deviceScaleFactor=1, mobile=False)
                b.js("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))", wait=True)

            def load(path):
                b.cdp("Page.navigate", url=url + path)
                b.wait(f"new URL(location.href).searchParams.get('mode') === "
                       f"new URL({json.dumps(path)},location.href).searchParams.get('mode') && q('#mcp-mode:not(:disabled)')!==null")

            def click(selector):
                b.click(b.point(selector))

            def desk():
                click("#mcp-mode")
                b.wait("!!q('#mcp-workspace:not([hidden]):not([aria-busy]) .mf-app')")

            def layout():
                for width in WIDTHS:
                    resize(width)
                    self.assertTrue(b.js("""[...document.querySelectorAll('#mcp-workspace, #mcp-workspace *')]
                        .every(el=>el.clientWidth===0 || el.scrollWidth <= el.clientWidth+1 ||
                            getComputedStyle(el).textOverflow==='ellipsis')"""),
                        (width, b.js("""[...q('#mcp-workspace').querySelectorAll('*')]
                        .filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1)
                        .map(el=>[el.tagName,el.className,el.clientWidth,el.scrollWidth])""")))

            load("/?project=shore&mode=cut")
            for width in WIDTHS:
                resize(width)
                check_workspace_header(b, width)
            desk()
            for width in WIDTHS:
                resize(width)
                check_workspace_header(b, width)
            self.assertFalse(b.js("!!control('请 Agent 核对')"))
            click("#cut-mode")
            b.wait("q('#cut-mode').ariaPressed==='true' && q('#mcp-workspace').hidden")
            resize(1260)
            load("/?project=shore&t=0.5&layer=title")
            b.js("q('#motion-text').value='保留这份草稿';q('#motion-text').dispatchEvent(new Event('input'))")
            desk()
            b.wait("q('.mf-context').innerText.includes('合成标题')")
            layout()
            b.js("control('关联已有工程').click()")
            b.wait("q('#mcp-workspace form input')===document.activeElement")
            layout()
            b.js("""(() => {
              const form=q('#mcp-workspace form');
              const fields=form.querySelectorAll('input');
              ['<i>潮起</i>','P-1','G05/L02','对白、字幕、配乐'].forEach((v,i)=>fields[i].value=v);
              form.dispatchEvent(new Event('input'));
            })()""")
            click("#motion-mode")
            b.wait("q('#motion-mode').ariaPressed==='true'")
            self.assertEqual(b.js("q('#motion-text').value"), "保留这份草稿")
            desk()
            b.js("control('继续未保存的关联').click()")
            self.assertEqual(b.js("q('#mcp-workspace input').value"), "<i>潮起</i>")
            b.js("q('#mcp-workspace form').requestSubmit()")
            b.wait("!!q('.mf-pick[aria-pressed=true]')")
            self.assertFalse(b.js("!!q('.mf-pick i')"))
            self.assertTrue(b.js("q('#mcp-workspace article').innerText.includes('title')"))
            b.js("control('解除关联').click()")
            b.cdp("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
            b.wait("!!control('解除关联')")
            b.cdp("Input.dispatchKeyEvent", type="keyDown", key="Delete", code="Delete", windowsVirtualKeyCode=46)
            b.js("history.back()")
            b.wait("q('#mcp-workspace').hidden")
            b.js("history.forward()")
            b.wait("!!q('#mcp-workspace:not([hidden]):not([aria-busy]) .mf-pick')")
            click("#review-link")
            b.wait("document.body.classList.contains('reviewing') && q('#review-back').ariaLabel==='返回MCP'")
            click("#review-back")
            b.wait("!document.body.classList.contains('reviewing') && q('#mcp-mode').ariaPressed==='true'")
            resize(1200)
            local_apps.APP_DIR.mkdir(exist_ok=True, parents=True)
            (local_apps.APP_DIR / "ae").touch()
            def request(**kwargs):
                return finishing.request(spec, kwargs, project_id="shore")
            model = request(action="list")
            link = model["links"][0]
            self.assertEqual(link["useId"], "title")
            for values in (dict(scale=106, text="旧名"), dict(text="潮起")):
                model = request(action="observe", id=link["id"], projectId=link["projectId"],
                    targetId=link["targetId"], revision=model["revision"], values=values,
                    hostVersion="test", connectorVersion="mock", evidence="fixture")
            b.js("control('刷新记录').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('上次 106')")
            self.assertTrue(b.js("q('#mcp-workspace article').innerText.includes('旧名 → 潮起')"))
            colors = set()
            for theme in ("dark", "light"):
                b.cdp("Emulation.setEmulatedMedia", features=[{"name":"prefers-color-scheme","value":theme}])
                colors.add(b.js("getComputedStyle(q('#mcp-workspace')).color"))
                layout()
            self.assertEqual(len(colors), 2)
            resize(1200)
            reserved = request(action="prepare", operation="title", dryRun=False, text="潮落",
                revision=model["revision"], id=link["id"], requestId="test-shore-01")
            b.js("control('刷新记录').click()")
            b.wait("!!control('查看目标与回执')")
            self.assertFalse(b.js("!!control('解除关联')"))
            b.js("control('查看目标与回执').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('潮起 → 潮落')")
            b.js("control('关联工程').click()")
            b.wait("q('.toolbar [data-agent-connect]').dataset.health==='ready'")
            b.js("control('请 Agent 核对').click()")
            b.js("control('取消').click()")
            queue.assert_not_called()
            b.js("control('请 Agent 核对').click();control('发送核对请求').click()")
            b.wait("q('.mf-status').innerText.includes('入队')")
            queue.assert_called_once()
            self.assertTrue(queue.call_args.args[2].motion["finishing"])
            note = queue.call_args.args[2].notes[0].text
            self.assertIn("recover",note)
            self.assertNotIn("<i>",note)
            request(action="recover", requestId="test-shore-01", id=link["id"], projectId=link["projectId"],
                targetId=link["targetId"], revision=reserved["revision"], values=dict(text="潮落"),
                hostVersion="test", connectorVersion="mock", evidence="fixture")
            b.js("control('刷新记录').click()")
            b.wait("!!control('解除关联') && !q('#mcp-workspace').ariaBusy")
            b.js("control('解除关联').click();control('确认解除').click()")
            b.wait("!q('.mf-pick')")
            b.js("control('关联历史').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('读数与目标一致')")
            self.assertTrue(b.js("q('#mcp-workspace article').innerText.includes('解除关联')"))
            b.js("control('关联工程').click()")
            # Keep a preflight in flight to ensure cancellation never posts a write.
            b.js("""window.savedFetch=window.fetch;
                window.fetch=(path,options)=>path.startsWith('/api/finishing') &&
                  JSON.parse(options.body).action==='package' ?
                    new Promise((_,reject)=>options.signal.addEventListener('abort',()=>reject(options.signal.reason))) :
                    savedFetch(path,options);
                control('新建工程').click()""")
            b.wait("!control('取消读取').hidden")
            b.js("control('取消读取').click()")
            b.wait("q('.mf-status').innerText.includes('已取消')")
            b.js("window.fetch=savedFetch;control('取消').click()")
            b.js("document.querySelectorAll('.mf-app')[2].click();control('打包工程').click()")
            b.wait("q('.mf-next')?.hidden===false")
            b.js("q('#mcp-workspace select').value='relink'; q('#mcp-workspace select').dispatchEvent(new Event('change'))")
            b.wait("q('.mf-next')?.href?.includes('includeMedia=false')")
            click(".mf-next")
            b.wait("q('#bundle-dialog')?.open && q('#jianying-media').value==='relink'")
            self.assertTrue(b.js("q('#bundle-ok').innerText.includes('不含原片')"))
            click("#bundle-cancel")
            load("/?project=shore&mode=story&production=drama&stage=outline")
            desk()
            layout()
            click("#story-mode")
            b.wait("q('#mcp-workspace').hidden && q('#story-mode').ariaPressed==='true'")
            load("/?project=shore&mode=mcp")
            b.wait("q('#mcp-mode').ariaPressed==='true'")
            queue.assert_called_once()
            b.cdp("Page.navigate", url=url+"/settings?project=shore")
            b.wait("q('#ae .app-switch')?.ariaChecked==='true'")
            self.assertTrue(b.js("['pr','jianying'].every(id=>q('#'+id+' .app-switch').ariaChecked==='false')"))
            b.js("q('#ae .app-switch').click()")
            b.wait("q('#ae .app-switch')?.ariaChecked==='false'")
            self.assertFalse((local_apps.APP_DIR / "ae").exists())

    def test_only_explicit_request_can_bind_current_selection(self):
        with self.studio() as (b, url, spec, queue):
            local_apps.APP_DIR.mkdir(exist_ok=True, parents=True)
            (local_apps.APP_DIR / "ae").touch()
            b.cdp("Page.navigate", url=url+"/?project=shore&mode=mcp&layer=title")
            b.wait("!!control('请 Agent 核对') && q('.toolbar [data-agent-connect]').dataset.health==='ready'")
            b.js("control('请 Agent 核对').click()")
            self.assertFalse(b.js("q('#mcp-workspace input').checked"))
            b.js("q('#mcp-workspace input').click()")
            queue.assert_not_called()
            (local_apps.APP_DIR / "ae").unlink()
            b.js("control('发送核对请求').click()")
            b.wait("q('.mf-status').innerText.includes('已变化')")
            queue.assert_not_called()
            (local_apps.APP_DIR / "ae").touch()
            b.js("control('刷新记录').click()")
            b.wait("!!control('请 Agent 核对') && !q('#mcp-workspace').ariaBusy")
            b.js("control('请 Agent 核对').click();q('#mcp-workspace input').click();control('发送核对请求').click()")
            b.wait("!!control('查看核对回执')")
            queue.assert_called_once()
            request = queue.call_args.args[2]
            self.assertIn("action=bind", request.notes[0].text)
            self.assertEqual(request.motion["id"], "title")
            self.assertTrue(request.motion["finishing"])
            b.js("control('查看核对回执').click()")
            b.wait("!q('#mcp-workspace').ariaBusy")
            queue.assert_called_once()
            self.assertFalse(finishing.request(spec, {}, project_id="shore")["links"])

    def test_export_requires_confirmation_and_old_service_cannot_include_media(self):
        with self.studio() as (b, url, spec, queue):
            for old in ("1", "0"):
                b.cdp("Page.navigate", url=url + "/export?project=shore&package=jianying&includeMedia=false&old=" + old)
                b.wait(f"location.search.includes('old={old}') && q('#bundle-dialog')?.open")
                self.assertEqual(b.js("q('#jianying-media').value"), "relink")
                self.assertEqual(b.js("submissions.length"), 0)
                self.assertTrue(b.js("q('#export-engine').options[1].disabled"))
                self.assertEqual(b.js("q('#bundle-ok').disabled"), old == "1")
                b.js("q('#bundle-ok').click()")
                if old == "1":
                    self.assertTrue(b.js("q('#jianying-detail').innerText.includes('不支持')"))
                    self.assertEqual(b.js("submissions.length"), 0)
                else:
                    b.wait("submissions.length===1")
                    self.assertEqual(b.js("submissions[0].format"), "jianying")
                    self.assertFalse(b.js("submissions[0].includeMedia"))
            queue.assert_not_called()

    def test_ae_candidate_registration_and_timeline_readback_are_separate(self):
        with self.studio(video=True) as (b, url, spec, queue):
            def request(action, **options):
                return finishing.request(spec, dict(action=action, **options), project_id="shore")

            model = request("bind", revision=request("list")["revision"], app="ae", useId="second",
                            label="海面", projectId="P1", targetId="G2")
            request("candidate", revision=model["revision"], id=model["id"], requestId="test-video-01",
                    assetId="candidate", evidence="render-fixture")
            b.cdp("Page.navigate", url=url+"/?project=shore&mode=mcp&layer=second")
            b.wait("!!control('核对候选入轨')")
            self.assertFalse(b.js("!!control('请 Agent 核对')"))
            self.assertTrue(b.js("q('#mcp-workspace article').innerText.includes('已登记 1 份')"))
            b.js("control('预检单镜依赖').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('工程帧区间')")
            self.assertTrue(b.js("q('#mcp-workspace article').innerText.includes('original')"))
            b.js("control('关联工程').click();control('核对候选入轨').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('candidate · 尚未入轨')")
            b.js("control('关联历史').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('登记回传候选')")
            b.js("control('查看目标与回执').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('回传候选 · candidate')")
            b.js("control('核对候选入轨').click()")
            b.wait("q('#mcp-workspace article').innerText.includes('candidate · 尚未入轨')")
            queue.assert_not_called()
