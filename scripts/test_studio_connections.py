"""Exercise the real Studio pages against an isolated test conversation."""

import json
import subprocess
import unittest
from unittest.mock import patch

from motionforge.io import atomic_json
from motionforge.studio import codex_images, local_apps, review, review_thread
from scripts.test_three_studio import StudioBrowser


class ConnectionBrowser(StudioBrowser):
    def setUp(self):
        self.client = self.enterContext(patch("motionforge.studio.codex_queue.CodexQueue")).return_value
        self.client.resume_cli = None
        self.client.submit.return_value = True
        self.thread = "11112222-3333-4444-8555-666677778888"
        self.client.thread_page.return_value = [dict(thread=self.thread, title="接收 <核对> 任务", updated=1700000000)], None
        super().setUp()

    def open(self, suffix=""):
        self.js("document.documentElement.dataset.old = 'yes'")
        self.call("Page.navigate", url=self.address + "/?project=demo" + suffix)
        self.wait(lambda: self.js("!document.documentElement.dataset.old && "
                                  "document.querySelector('[data-agent-connect]')?.disabled === false"))

    def status(self):
        return self.js("document.body.innerText.slice(0,700)") or ""

    def test_saved_binding_offline_status_and_recovery(self):
        review_thread.set_binding(self.root, "demo", self.thread)
        self.client.check_thread.side_effect = OSError("本地连接已断开")
        self.open()
        self.wait(lambda: self.js("document.querySelector('[data-agent-connect]').dataset.health === 'offline'"))
        self.assertIn("已断开", self.js("document.querySelector('[data-agent-connect]').title"))
        self.client.check_thread.side_effect = None
        self.open()
        self.wait(lambda: self.js("document.querySelector('[data-agent-connect]').dataset.health === 'ready'"))
        self.client.submit.assert_not_called()

    def test_automatic_recheck_during_story_draft_only_probes(self):
        review_thread.set_binding(self.root, "demo", self.thread)
        self.client.check_thread.side_effect = OSError("本地连接已断开")
        self.story_fixture()
        self.js("""document.querySelector('button.notes').click();
          window.note=document.querySelector('textarea[aria-label$="修改意见"]');
          note.value='保留这条意见';note.dispatchEvent(new Event('input'))""")
        self.wait(lambda: self.js("""document.querySelector('.agent-link')?.textContent === '重连 Agent'
          && !document.querySelector('.agent-link').hidden"""))
        self.client.check_thread.side_effect = None
        self.wait(lambda: self.js("""document.querySelector('[data-agent-connect]').dataset.health === 'ready'
          && document.querySelector('.agent-link').hidden"""))
        self.assertEqual(self.js("note.value"), "保留这条意见")
        self.assertEqual(review_thread.bound_thread(self.root, "demo"), self.thread)
        self.client.submit.assert_not_called()

    def test_late_receipt_after_queue_timeout(self):
        review_thread.set_binding(self.root, "demo", self.thread)
        self.client.submit.side_effect = subprocess.TimeoutExpired("queue", 5)
        self.open()
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.js("""const box=document.getElementById('motion-text');
          box.value='仅发一次'; box.dispatchEvent(new Event('input'));
          document.getElementById('motion-send').click()""")
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('核对发送回执')"))
        self.assertTrue(self.js("document.getElementById('motion-send').disabled"))
        incoming, = review.read_sheet(review_thread.sheet_path(self.root, "demo"), "demo").rounds
        self.assertTrue(incoming.deliveryUncertain)
        with patch.object(review_thread, "current_thread", return_value=self.thread):
            current = review_thread.receipt(self.root, "demo", incoming.id)
            self.assertEqual(current["text"], "仅发一次")
            review_thread.receipt(self.root, "demo", incoming.id, reply="收到")
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('已回复')"))
        self.assertEqual(self.js("box.value"), "")
        self.client.submit.assert_called_once()

    def test_lost_response_and_reload_query_receipt_without_replaying_submission(self):
        review_thread.set_binding(self.root, "demo", self.thread)
        self.open()
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.js("""
          window.realFetch = window.fetch.bind(window);
          window.fetch = async (url, options) => {
            const result = await realFetch(url, options);
            if (String(url).includes('motion/message') && options?.method === 'POST' && result.ok) {
              window.responseLost = true;
              throw TypeError('response interrupted');
            }
            return result;
          };
          const box = document.getElementById('motion-text');
          box.value = "不可重复投递"; box.dispatchEvent(new Event('input'));
          document.getElementById('motion-send').click();
        """)
        self.wait(lambda: self.js("window.responseLost === true"))
        self.open("&mode=cut")
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('已入队')"))
        self.assertEqual(self.js("document.getElementById('motion-text').value"), "")
        self.assertIsNone(self.js("sessionStorage.getItem('motion.draft.demo')"))
        self.client.submit.assert_called_once()

    def test_timeout_reload_does_not_resubmit_or_erase_new_draft(self):
        review_thread.set_binding(self.root, "demo", self.thread)
        self.client.submit.side_effect = subprocess.TimeoutExpired("queue", 5)
        self.open()
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.js("""const box=document.getElementById('motion-text');
            box.value='回执待查'; box.dispatchEvent(new Event('input')); document.getElementById('motion-send').click()""")
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('核对发送回执')"))
        self.js("""const key=Object.keys(sessionStorage).find(k=>k.startsWith('motion.receipt.demo.'));
          const data=JSON.parse(sessionStorage.getItem(key));
          sessionStorage.setItem(key,JSON.stringify({...data,start:Date.now()-40000}))""")
        self.open("&mode=cut")
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('重发前')"))
        self.js("""window.confirm=()=>{window.asked=true;return false};document.getElementById('motion-send').click()""")
        self.assertTrue(self.js("window.asked"))
        self.js("""const field=document.getElementById('motion-text');
          field.value='接下来的草稿'; field.dispatchEvent(new Event('input'))""")
        incoming, = review.read_sheet(review_thread.sheet_path(self.root, "demo"), "demo").rounds
        with patch.object(review_thread, "current_thread", return_value=self.thread):
            review_thread.receipt(self.root, "demo", incoming.id, reply="收到")
        self.open()
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('已回复')"))
        self.assertEqual(self.js("document.getElementById('motion-text').value"), "接下来的草稿")
        self.client.submit.assert_called_once()

    def test_unsent_draft_survives_reload_and_failure(self):
        self.open()
        self.js("const field=document.getElementById('motion-text'); field.value='未发送的草稿';"
                "field.dispatchEvent(new Event('input'))")
        self.open("&mode=cut")
        self.wait(lambda: self.js("document.getElementById('motion-text').value === '未发送的草稿'"))
        self.js("document.querySelector('[data-agent-connect]').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-picker[open] input[type=radio]')"))
        self.js("document.querySelector('.agent-choices label').click();"
                "document.querySelector('.agent-picker .primary').click()")
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.client.submit.side_effect = RuntimeError("临时中断")
        self.js("document.getElementById('motion-send').click()")
        self.wait(lambda: self.js("document.getElementById('motion-receipt').textContent.includes('临时中断')"))
        self.client.submit.assert_called_once()
        self.open()
        self.assertEqual(self.js("document.getElementById('motion-text').value"), "未发送的草稿")
        self.client.submit.assert_called_once()

    def test_connection_and_draft(self):
        self.open()
        self.js("const box = document.getElementById('motion-text'); box.value='连接回归';"
                "box.dispatchEvent(new Event('input')); document.getElementById('motion-send').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-picker[open] input[type=radio]')"))
        self.assertIn("接收 <核对> 任务", self.js("document.querySelector('.agent-picker').innerText"))
        self.assertNotIn(self.thread, self.js("document.querySelector('.agent-picker').outerHTML"))
        self.js("document.querySelector('.agent-choices label').click();"
                "document.querySelector('.agent-share input').click();"
                "document.querySelector('.agent-picker .primary').click()")
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.assertEqual(self.js("box.value"), "连接回归")
        self.client.submit.assert_not_called()
        self.assertEqual(review_thread.project_thread(self.root, "demo"), self.thread)
        self.js("document.getElementById('motion-send').click()")
        self.wait(lambda: self.js("box.value === ''"))
        self.assertIsNone(self.js("sessionStorage.getItem('motion.draft.demo')"))
        self.client.submit.assert_called_once()
        self.assertEqual(self.client.submit.call_args.args[0], self.thread)
        self.assertIn("已入队", self.js("document.getElementById('motion-receipt').textContent"))
        for suffix in ("&mode=cut", "&review=1", "&mode=story&page=board"):
            self.open(suffix)
            self.wait(lambda: self.js("document.querySelector('[data-agent-connect]').dataset.bound === 'true'"))
            self.js("[...document.querySelectorAll('[data-agent-connect]')].find(el => el.offsetWidth > 0).click()")
            self.wait(lambda: self.js("!!document.querySelector('.agent-choices input:checked')"))
            self.assertIn("已连通", self.js("document.querySelector('.agent-feedback').textContent"))
            self.js("document.querySelector('.agent-picker').close()")

    def story_fixture(self):
        spec = json.loads(self.spec.read_text(encoding="utf-8"))
        spec["story"] = [dict(id="intro", title="测试镜头")]
        atomic_json(self.spec, spec)
        self.open("&mode=story&page=board")
        self.wait(lambda: self.js("!!document.querySelector('button.notes')"))

    def choose_chat(self):
        self.wait(lambda: self.js("!!document.querySelector('.agent-picker[open] input[type=radio]')"))
        self.js("document.querySelector('.agent-choices label').click();"
                "document.querySelector('.agent-picker .primary').click()")
        self.wait(lambda: self.js("!document.querySelector('.agent-picker[open]')"))
        self.client.submit.assert_not_called()

    def test_switched_recipient_cannot_take_an_open_motion_draft(self):
        other = "99992222-3333-4444-8555-666677778888"
        review_thread.set_binding(self.root, "demo", other)
        self.open()
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.js("""const field=document.getElementById('motion-text');
          field.value='原对话的草稿'; field.dispatchEvent(new Event('input'))""")
        review_thread.set_binding(self.root, "demo", self.thread)
        self.js("""dispatchEvent(new StorageEvent('storage',{key:'motion.agent.binding',
          newValue:JSON.stringify(['demo',Date.now()])}))""")
        self.wait(lambda: self.js("document.getElementById('motion-send').title.includes('核对')"))
        self.open("&mode=cut")
        self.wait(lambda: self.js("document.getElementById('motion-send').title.includes('核对')"))
        self.js("document.getElementById('motion-send').click()")
        self.choose_chat()
        self.wait(lambda: self.js("document.getElementById('motion-send').title.startsWith('发送给')"))
        self.assertEqual(self.js("document.getElementById('motion-text').value"), "原对话的草稿")
        self.client.submit.assert_not_called()
        self.js("document.getElementById('motion-send').click()")
        self.wait(lambda: self.js("document.getElementById('motion-text').value===''"))
        self.assertIsNone(self.js("sessionStorage.getItem('motion.draftTarget.demo')"))
        self.client.submit.assert_called_once()
        self.assertEqual(self.client.submit.call_args.args[0], self.thread)

    def test_story_cross_tab_binding_change_requires_recheck(self):
        self.story_fixture()
        self.js("""document.querySelector('button.notes').click();
          window.field=document.querySelector('textarea[aria-label$="修改意见"]');
          field.value='保留这句'; field.dispatchEvent(new Event('input'))""")
        review_thread.set_binding(self.root, "demo", self.thread)
        self.js("""dispatchEvent(new StorageEvent('storage',{key:'motion.agent.binding',
          newValue:JSON.stringify(['demo',Date.now()])}))""")
        self.wait(lambda: self.js("document.querySelector('.agent-link').textContent==='核对对话'"))
        self.js("field.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true}))")
        self.client.submit.assert_not_called()
        self.open("&mode=story&page=board")
        self.wait(lambda: self.js("!!document.querySelector('button.notes')"))
        self.js("""document.querySelector('button.notes').click();
          window.field=document.querySelector('textarea[aria-label$="修改意见"]')""")
        self.assertEqual(self.js("document.querySelector('.agent-link').textContent"), "核对对话")
        self.js("field.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true}))")
        self.client.submit.assert_not_called()
        self.js("document.querySelector('.agent-link').click()")
        self.choose_chat()
        self.wait(lambda: self.js("document.querySelector('.agent-link').hidden && document.activeElement===field"))
        self.assertEqual(self.js("field.value"), "保留这句")

    def test_original_video_lost_ack_protects_draft_until_explicit_retry(self):
        from scripts.clock_cards import clock_cards
        folder = self.root / "demo/02-work/film"
        folder.mkdir(parents=True)
        atomic_json(folder / "shot.json", dict(submit="clip-1", node="local", prompt="合成测试"))
        clock_cards(folder / "shot.mp4", 72)
        review_thread.set_binding(self.root, "demo", self.thread)
        self.client.submit.side_effect = subprocess.TimeoutExpired("queue", 5)
        self.story_fixture()
        self.js("document.getElementById('production').click()")
        self.wait(lambda: self.js("!!document.querySelector('.screen-note')"))
        self.assertIn("sourceRevision=", self.js("document.querySelector('.screen-film video').src"))
        self.js("""document.querySelector('.screen-note').click();
          window.field=document.querySelector('.screen-input textarea');
          window.submitNote=document.querySelector('.screen-input .primary');
          field.value='只修改本镜';field.dispatchEvent(new Event('input'));submitNote.click()""")
        self.wait(lambda: self.js("!submitNote.disabled&&submitNote.title.includes('确认送达')"))
        self.client.submit.assert_called_once()
        self.js("submitNote.click()")
        self.wait(lambda: self.js("document.getElementById('confirm').open"))
        self.js("document.querySelector('#confirm [value=cancel]').click()")
        self.wait(lambda: self.js("!document.getElementById('confirm').open"))
        self.client.submit.assert_called_once()
        self.assertEqual(self.js("field.value"), "只修改本镜")
        self.client.submit.side_effect = None
        self.js("submitNote.click()")
        self.wait(lambda: self.js("document.getElementById('confirm').open"))
        self.js("document.querySelector('#confirm [value=sync]').click()")
        self.wait(lambda: self.js("!field.isConnected"))
        self.assertEqual(self.client.submit.call_count, 2)
        receipts = review.read_sheet(review_thread.sheet_path(self.root, "demo"), "demo").rounds
        self.assertEqual([row.deliveryUncertain for row in receipts], [True, False])
        self.assertEqual(receipts[-1].motion["take"]["taskId"], "clip-1")

    def test_story_draft_can_connect_in_place_without_sending(self):
        self.story_fixture()
        self.js("""document.querySelector('button.notes').click();
          window.field=document.querySelector('textarea[aria-label$="修改意见"]');
          field.value='核对这镜';field.dispatchEvent(new Event('input'));
          document.querySelector('.agent-link').click()""")
        self.choose_chat()
        self.wait(lambda: self.js("document.querySelector('.agent-link').hidden && document.activeElement===field"))
        self.assertEqual(self.js("field.value"), "核对这镜")
        self.client.submit.assert_not_called()
        self.client.submit.side_effect = subprocess.TimeoutExpired("queue", 5)
        self.client.contains_message.return_value = True
        self.js("field.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true}))")
        self.wait(lambda: self.js("field.value===''"))
        self.assertIn("已在接收队列中核实", self.js("document.getElementById('notice').textContent"))
        self.client.submit.assert_called_once()

    def test_story_single_task_connect_retains_selection_and_input(self):
        self.story_fixture()
        self.js("document.getElementById('board-status').click()")
        self.wait(lambda: self.js("!!document.querySelector('dialog[open] .batch-start')"))
        self.js("""document.querySelector('.batch-start').click();
          window.batch=document.querySelector('dialog.image-batch');
          batch.querySelector('section input').checked=true;
          batch.querySelector('[aria-label=画幅]').value='16:9';
          window.promptField=batch.querySelector('[aria-label=统一画面要求]');
          promptField.value='保留我的选择';promptField.dispatchEvent(new Event('input',{bubbles:true}))""")
        self.assertTrue(self.js("batch.querySelector('footer .primary').disabled"))
        self.js("batch.querySelector('.agent-link').click()")
        self.choose_chat()
        self.wait(lambda: self.js("batch.open && !batch.querySelector('footer .primary').disabled"))
        self.assertEqual(self.js("promptField.value"), "保留我的选择")
        self.assertTrue(self.js("batch.querySelector('section input').checked"))
        self.client.submit.assert_not_called()

    def test_batch_reopens_then_recovers_lost_response_without_resubmitting(self):
        review_thread.set_binding(self.root, "demo", self.thread)
        self.story_fixture()

        def batch():
            self.js("document.getElementById('board-status').click()")
            self.wait(lambda:self.js("!!document.querySelector('dialog[open] .batch-start')"))
            self.js("""document.querySelector('.batch-start').click();
              window.form=document.querySelector('dialog.image-batch');
              window.main=form.querySelector('[aria-label=统一画面要求]');
              window.extra=form.querySelector('.individual textarea')""")
        batch()
        self.js("""form.querySelector('section input').checked=true;
            form.querySelector('[aria-label=画幅]').value='16:9';
            main.value='共同要求'; extra.value='这个镜头的补充';
            extra.dispatchEvent(new Event('input',{bubbles:true}))""")
        self.open("&mode=story&page=board")
        self.wait(lambda:self.js("!!document.querySelector('button.notes')"))
        batch()
        self.assertEqual(self.js("[main.value,extra.value,form.querySelector('section input').checked,"
                                 "form.querySelector('[aria-label=画幅]').value]"),
                         ["共同要求","这个镜头的补充",True,"16:9"])
        self.js("""const originalFetch=window.fetch;
            window.dropped=0;
            window.fetch=async(url,init)=>{
              const r=await originalFetch(url,init);
              if(String(url).startsWith('/api/story/images?') && r.ok && !JSON.parse(init.body).dryRun){
                dropped++;throw new TypeError("response dropped");
              }
              return r;
            };
            form.querySelector('footer .primary').click()""")
        self.wait(lambda:self.js("dropped===1 && !form.open"))
        self.assertIn("已核对到本批回执",self.js("document.body.innerText"))
        self.assertIsNone(self.js("sessionStorage.getItem('mf.batch.demo')"))
        self.client.submit.assert_called_once()

    def test_workshop_draft_survives_error_reload_and_binding_change(self):
        from motionforge.studio.cut_edits import compile_edits
        from tests.test_story_drama import draft, changes
        from tests.test_story_workshop import card
        spec = json.loads(self.spec.read_text(encoding="utf-8"))
        edits = changes(draft("novel","他站在海边。"),card("C1","character","小王",description="穿蓝色衣服。"))
        atomic_json(self.spec,compile_edits(spec,edits)[0])
        other = "99992222-3333-4444-8555-666677778888"
        review_thread.set_binding(self.root, "demo", other)

        def enter():
            self.open("&mode=story&production=drama&workshop=character")
            self.wait(lambda:self.js("!!document.querySelector('.cw-plan')"))
            self.js("window.q=s=>document.querySelector(s);q('.cw-plan').click()")
            self.wait(lambda:self.js("!!q('.cw-note')"))
        enter()
        self.js("""const originalFetch=window.fetch;
          window.fetch=async(url,init)=>String(url).startsWith('/api/story/drama/request?')
            ?new Response('{"detail":"测试投递失败"}',{status:503}):originalFetch(url,init);
          q('.cw-note').value='保留蓝色衣服';
          q('.cw-note').dispatchEvent(new Event('input'));q('.cw-bottom .primary').click()""")
        self.wait(lambda:self.js("q('.drama-alert')?.textContent.includes('测试投递失败')"))
        self.client.submit.assert_not_called()
        review_thread.set_binding(self.root, "demo", self.thread)
        enter()
        self.assertEqual(self.js("q('.cw-note').value"),"保留蓝色衣服")
        self.assertTrue(self.js("q('.cw-bottom .primary').disabled"))
        self.js("q('.cw-bottom .agent-link').click()")
        self.choose_chat()
        self.wait(lambda:self.js("!q('.cw-bottom .primary').disabled"))
        self.js("q('.cw-bottom .primary').click()")
        self.wait(lambda:self.client.submit.call_count == 1)
        self.assertEqual(self.client.submit.call_args.args[0], self.thread)

    def test_settings_open_reads_flags_without_probes_and_reflects_revocation(self):
        apps = self.root / "test-apps"
        apps.mkdir()
        (apps / "blender").touch()
        self.enterContext(patch.object(local_apps, "APP_DIR", apps))
        self.enterContext(patch("motionforge.studio.api_settings.APISettings.read",return_value=dict(pool=[])))
        probe = self.enterContext(patch.object(local_apps, "check_app",side_effect=AssertionError))
        self.call("Page.navigate",url=self.address+"/settings?project=demo")
        self.wait(lambda:self.js("!!document.querySelector('#blender .app-switch:enabled')"))
        self.assertEqual(self.js("document.querySelector('#blender .app-switch').ariaChecked"), "true")
        (apps / "blender").unlink()
        self.js("window.dispatchEvent(new Event('focus'))")
        self.wait(lambda:self.js("document.querySelector('#blender .app-switch').ariaChecked==='false'"))
        probe.assert_not_called()
        self.client.warm.assert_not_called()

    def test_codex_batch_switch_preserves_draft_and_requires_separate_confirmation(self):
        apps = self.root / "test-apps"
        self.enterContext(patch.object(local_apps, "APP_DIR", apps))
        self.enterContext(patch("plugins.wsmj.controller.manage",return_value=dict(enabled=False,status="未启用",detail="")))
        self.enterContext(patch("motionforge.studio.api_settings.APISettings.read",return_value=dict(pool=[])))
        check = self.enterContext(patch.object(codex_images,"preflight",
            return_value=codex_images.Worker("codex.exe","test-light","low")))
        launch = self.enterContext(patch.object(codex_images,"run"))
        self.call("Emulation.setDeviceMetricsOverride",width=360,height=740,deviceScaleFactor=1,mobile=False)
        self.call("Page.navigate",url=self.address+"/settings?project=demo#codex")
        self.wait(lambda:self.js("!!document.querySelector('#codex .app-switch:enabled')"))
        self.assertFalse(self.js("document.documentElement.scrollWidth>innerWidth"))
        self.assertEqual(self.js("document.querySelector('#codex b').textContent"),"未启用")
        check.assert_not_called()
        self.js("window.switcher=document.querySelector('#codex .app-switch');switcher.click()")
        self.wait(lambda:self.js("!switcher.disabled&&switcher.ariaChecked==='true'"))
        self.assertIn("已就绪",self.js("document.getElementById('codex').innerText"))
        self.assertTrue((apps/"codex").is_file())
        self.js("switcher.click()")
        self.wait(lambda:self.js("!switcher.disabled&&switcher.ariaChecked==='false'"))
        self.assertFalse((apps/"codex").exists())
        self.call("Emulation.clearDeviceMetricsOverride")
        self.story_fixture()
        self.js("document.getElementById('board-status').click()")
        self.wait(lambda:self.js("!!document.querySelector('dialog[open] .batch-start')"))
        self.js("""document.querySelector('.batch-start').click();
          window.batch=document.querySelector('dialog.image-batch');
          batch.querySelector('section input').checked=true;
          batch.querySelector('[aria-label=画幅]').value='16:9';
          batch.querySelector('[aria-label=每镜数量]').value='2';
          window.promptField=batch.querySelector('[aria-label=统一画面要求]');
          promptField.value='保留选中镜头和文字';promptField.dispatchEvent(new Event('input',{bubbles:true}));
          window.submitBatch=batch.querySelector('footer .primary')""")
        self.wait(lambda:self.js("!!batch.querySelector('.image-access:not([hidden])')"))
        self.assertTrue(self.js("submitBatch.disabled&&!batch.querySelector('footer button').disabled"))
        self.assertTrue(self.js("batch.querySelector('.image-access').href.endsWith('/settings?project=demo#codex')"))
        self.assertIn("开启",self.js("batch.querySelector('[role=status]').textContent"))
        check.side_effect = codex_images.ImageError("请登录 ChatGPT","未登录")
        local_apps.check_app("codex",action="enable")
        self.js("dispatchEvent(new Event('focus'))")
        self.wait(lambda:self.js("batch.querySelector('[role=status]').textContent.includes('登录')"))
        self.assertTrue(self.js("submitBatch.disabled"))
        check.side_effect = None
        self.js("dispatchEvent(new StorageEvent('storage',{key:'motion.codex.images'}))")
        self.wait(lambda:self.js("!submitBatch.disabled"))
        self.assertTrue(self.js("batch.querySelector('.image-access').hidden && batch.querySelector('.agent-link').hidden"))
        self.assertEqual(self.js("promptField.value"),"保留选中镜头和文字")
        self.assertEqual(self.js("submitBatch.textContent"),"生成 2 张")
        local_apps.check_app("codex",action="disable")
        self.js("dispatchEvent(new Event('focus'))")
        self.wait(lambda:self.js("submitBatch.disabled&&!batch.querySelector('.image-access').hidden"))
        self.js("batch.close()")
        launch.assert_not_called()
        self.client.submit.assert_not_called()

    def test_story_late_reply_keeps_new_draft(self):
        spec = json.loads(self.spec.read_text(encoding="utf-8"))
        spec["story"] = [dict(id="intro", title="测试镜头")]
        atomic_json(self.spec, spec)
        review_thread.set_binding(self.root, "demo", self.thread)
        self.client.submit.side_effect = subprocess.TimeoutExpired("queue", 5)
        self.open("&mode=story&page=board")
        self.wait(lambda: self.js("!!document.querySelector('button.notes')"))
        self.js("""document.querySelector('button.notes').click();
          window.field=document.querySelector('textarea[aria-label$="修改意见"]');
          window.writeDraft=text=>{field.value=text; field.dispatchEvent(new Event('input'))};
          writeDraft('旧草稿');
          field.dispatchEvent(new KeyboardEvent('keydown',{key:"Enter",ctrlKey:true}))""")
        self.wait(lambda: self.js("document.body.textContent.includes('待确认送达')"))
        self.assertEqual(self.js("field.value"), "旧草稿")
        self.js("writeDraft('已换新内容')")
        incoming, = review.read_sheet(review_thread.sheet_path(self.root, "demo"), "demo").rounds
        with patch.object(review_thread, "current_thread", return_value=self.thread):
            review_thread.receipt(self.root, "demo", incoming.id, reply="旧意见已收到")
        self.wait(lambda: self.js("document.body.textContent.includes('旧意见已收到')"))
        self.assertEqual(self.js("field.value"), "已换新内容")
        self.client.submit.assert_called_once()

    def test_picker_timeout_and_uncertain_selection_can_be_checked_without_resending(self):
        self.open()
        self.js("""const originalFetch = window.fetch.bind(window);
          window.fetch = async (url, options) => {
            const path = String(url).split('?')[0];
            if (path.endsWith('/agent/conversations') && !window.timedOut) {
              if (!options.signal) throw Error('missing read deadline');
              window.timedOut = true;
              throw new DOMException('timeout', 'TimeoutError');
            }
            const result = await originalFetch(url, options);
            if (path.endsWith('/agent/connection') && result.ok && options.signal)
              throw new DOMException('timeout', 'TimeoutError');
            return result;
          };
          document.querySelector('[data-agent-connect]').click()""")
        self.wait(lambda: self.js("document.querySelector('.agent-feedback').textContent.includes('读取本机对话超时')"))
        self.js("document.querySelector('.agent-search button').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-choices input')"))
        self.js("document.querySelector('.agent-choices label').click();"
                "document.querySelector('.agent-picker .primary').click()")
        self.wait(lambda: self.js("document.querySelector('.agent-feedback').textContent.includes('尚未确认')"))
        self.assertTrue(self.js("document.querySelector('.agent-picker .primary').disabled"))
        self.js("document.querySelector('.agent-search button').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-choices input:checked')"))
        self.assertEqual(review_thread.bound_thread(self.root, "demo"), self.thread)
        self.client.submit.assert_not_called()

    def test_fast_reopen_does_not_lose_the_new_list_to_a_late_close(self):
        self.open()
        self.js("document.querySelector('[data-agent-connect]').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-choices input')"))
        # The browser queues the close event. Ensure the second request finishes
        # after that event, even on a fast loopback connection.
        self.js("""(async () => {
          const dialog = document.querySelector('.agent-picker');
          const closed = new Promise(resolve => dialog.addEventListener('close', resolve, {once:true}));
          const realFetch = window.fetch;
          const loaded = new Promise(resolve => {
            window.fetch = async (...args) => {
              const response = await realFetch(...args);
              if (String(args[0]).includes('/agent/conversations')) {
                await closed;
                const body = await response.json();
                response.json = async () => { setTimeout(resolve, 0); return body; };
              }
              return response;
            };
          });
          dialog.close();
          document.querySelector('[data-agent-connect]').click();
          await loaded;
          window.fetch = realFetch;
        })()""")
        self.assertTrue(self.js("!!document.querySelector('.agent-picker[open] .agent-choices input')"))
        self.client.submit.assert_not_called()

    def test_old_conversation_page_and_search_reset(self):
        first = self.client.thread_page.return_value[0]
        old = "aaaa2222-3333-4444-8555-666677778888"

        def page(workspace, search, cursor):
            if search:
                self.assertIsNone(cursor)
                return first, None
            if cursor:
                self.assertEqual(cursor, "private-cursor")
                return [dict(thread=old, title="更早的一轮", updated=9)], None
            return first, "private-cursor"

        self.client.thread_page.side_effect = page
        self.open()
        self.js("document.querySelector('[data-agent-connect]').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-pages:not([hidden]) button:last-child:enabled')"))
        self.js("document.querySelector('.agent-pages button:last-child').click()")
        self.wait(lambda: self.js("document.querySelector('.agent-choices').textContent.includes('更早的一轮')"))
        self.assertNotIn("private-cursor", self.js("document.querySelector('.agent-picker').outerHTML"))
        self.assertNotIn(old, self.js("document.querySelector('.agent-picker').outerHTML"))
        self.js("document.querySelector('.agent-choices label').click();"
                "document.querySelector('.agent-picker .primary').click()")
        self.wait(lambda: self.js("document.querySelector('[data-agent-connect]').dataset.health === 'ready'"))
        self.assertEqual(review_thread.bound_thread(self.root, "demo"), old)
        self.js("document.querySelector('[data-agent-connect]').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-pages:not([hidden]) button:last-child:enabled')"))
        self.js("document.querySelector('.agent-pages button:last-child').click()")
        self.wait(lambda: self.js("!!document.querySelector('.agent-choices input:checked')"))
        self.js("const q = document.querySelector('.agent-picker input[type=search]');"
                "q.value='接收';q.dispatchEvent(new Event('input'))")
        self.wait(lambda: self.js("document.querySelector('.agent-choices').textContent.includes('接收')"))
        self.assertTrue(self.js("document.querySelector('.agent-pages').hidden"))
        self.client.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
