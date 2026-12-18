"""Keyboard and independent recovery on the packaged synthetic Scope Ledger workspace."""

import re
import subprocess
import sys
from urllib.parse import urlsplit

import test_scope_browser as browser
from scope_qa_support import ManagedScope, ROOT
from test_scope_http import CHANGE


class ScopeKeyboardRecovery(browser.ScopeBrowserHarness):
    def keyboard_to(self,page,target,limit=40):
        for _ in range(limit):
            if target.evaluate('(element) => element === document.activeElement'):
                return
            page.keyboard.press('Tab')
        self.fail(f'Control inaccessible by Tab: {target}; active {page.evaluate("document.activeElement?.outerHTML")!r}')

    def two_demo_copies(self):
        source=ROOT/'examples'/'cafe-website-demo-backup.json'
        original=(source.read_bytes(),source.stat().st_mtime_ns)
        self.addCleanup(lambda:self.assertEqual((source.read_bytes(),source.stat().st_mtime_ns),original))
        apps=[]
        for directory,name in [('Первая копия 🌿','Смета — Угол I.json'),('Вторая копия 🍮','Смета — Угол II.json')]:
            folder=self.scratch/directory
            folder.mkdir()
            app=ManagedScope(folder,name)
            command=[sys.executable,'-B',str(ROOT/'server.py'),'restore-backup',str(source),'--db',str(app.data)]
            subprocess.run(command,check=True,capture_output=True,timeout=8)
            initial=app.checkpoint()
            self.assertNotEqual(subprocess.run(command,capture_output=True,timeout=8).returncode,0)
            self.assertEqual(app.checkpoint(),initial)
            app.start()
            self.addCleanup(app.stop)
            apps.append(app)
        self.assertNotEqual(apps[0].origin,apps[1].origin)
        return apps

    def open_isolated(self,app):
        context=self.browser.new_context(viewport={'width':480,'height':520},device_scale_factor=2,
            reduced_motion='reduce',locale='ru-RU',service_workers='block')
        self.addCleanup(context.close)
        origin=urlsplit(app.origin)
        def local(route):
            requested=urlsplit(route.request.url)
            if (requested.scheme,requested.netloc)!=(origin.scheme,origin.netloc):
                self.outside.append(route.request.url)
                route.abort('blockedbyclient')
            else:
                route.continue_()
        context.route('**/*',local)
        page=context.new_page()
        page.set_default_timeout(4000)
        page.on('pageerror',lambda error:self.errors.append(str(error)))
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/state') as initial:
            page.goto(app.origin,wait_until='domcontentloaded')
        self.assertEqual(initial.value.status,200)
        self.fit(page,480)
        self.assertEqual(page.evaluate('''() => [devicePixelRatio,
          matchMedia('(prefers-reduced-motion: reduce)').matches,
          getComputedStyle(document.documentElement).scrollBehavior,
          getComputedStyle(document.querySelector('#reload-state')).transitionDuration]'''),[2,True,'auto','0s'])
        return page

    def test_tab_pending_preview_stale_cancel_and_commit_with_two_unicode_demo_copies(self):
        a,b=self.two_demo_copies()
        expect=browser.expect
        page=self.open_isolated(a)
        ui=page.locator
        second=self.open_isolated(b)
        old=b.checkpoint()
        self.assertEqual(a.json_call('GET','/api/state'),b.json_call('GET','/api/state'))
        for tab in (page,second):
            expect(tab.locator('#total-baseline')).to_contain_text(re.compile(r'29\s750,00'))
            expect(tab.locator('#total-current')).to_contain_text(re.compile(r'31\s500,45'))
            expect(tab.locator('.change-status[data-status="proposed"]')).to_have_count(1)

        prev=a.checkpoint()
        state=a.json_call('GET','/api/state')[1]
        key=next(change['id'] for change in state['changes'] if change['status']=='proposed')
        approve=ui(f'.change-approve[data-change-id="{key}"]')
        dialog=ui('#confirm-dialog')
        apply=ui('#confirm-apply')
        cancel=ui('#confirm-cancel')
        retry=ui('#confirm-refresh')
        feedback=ui('#confirm-feedback')
        delayed=[]
        decisions=[]
        page.on('request',lambda request: decisions.append(request.url)
                if request.method=='POST' and urlsplit(request.url).path=='/api/decision' else None)
        def hold(route):
            response=route.fetch()
            self.assertEqual(response.status,200)
            delayed.append((route,response))
        page.route('**/api/decision/preview',hold,times=1)

        page.bring_to_front()
        page.keyboard.press('Tab')
        expect(page.locator('.skip-link')).to_be_focused()
        page.keyboard.press('Enter')
        self.keyboard_to(page,approve)
        page.keyboard.press('Enter')
        expect(cancel).to_be_focused()
        expect(feedback).to_contain_text('без записи')
        expect(apply).to_be_disabled()
        page.keyboard.press('Tab')
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        expect(approve).to_be_focused()
        self.assertEqual(a.checkpoint(),prev)
        self.assertEqual(decisions,[])
        self.assertEqual(len(delayed),1)
        from playwright.sync_api import Error as PlaywrightError
        try:
            delayed[0][0].fulfill(response=delayed[0][1])
        except PlaywrightError:
            pass

        code,newer=a.json_call('POST','/api/changes',{
            **CHANGE,'revision':state['revision'],'title':'Вымышленная работа из второй вкладки'})
        self.assertEqual(code,200,newer)
        saved=a.checkpoint()
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/decision/preview') as stale:
            page.keyboard.press('Enter')
        self.assertEqual(stale.value.status,409)
        expect(retry).to_be_visible()
        expect(apply).to_be_disabled()
        expect(feedback).to_contain_text('Запросите новый расчёт')
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        expect(approve).to_be_focused()
        self.assertEqual(a.checkpoint(),saved)
        self.assertEqual(decisions,[])

        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/decision/preview') as fresh:
            page.keyboard.press('Enter')
        self.assertEqual(fresh.value.status,200)
        expect(ui('#confirm-preview')).to_contain_text('После согласования')
        expect(apply).to_be_enabled()
        self.fit(page,480)
        self.assertTrue(dialog.evaluate('''node => {const r=node.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight+1;}'''))
        self.keyboard_to(page,apply)
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/decision') as commit:
            page.keyboard.press('Enter')
        self.assertEqual(commit.value.status,200)
        expect(dialog).to_be_hidden()
        expect(ui('#changes-heading')).to_be_focused()
        self.assertEqual(len(decisions),1)
        expect(ui('#total-current')).to_contain_text(re.compile(r'34\s875,45'))
        final=a.json_call('GET','/api/state')[1]
        self.assertEqual(final['revision'],newer['revision']+1)
        self.assertEqual(next(change['status'] for change in final['changes'] if change['id']==key),'approved')
        second.reload(wait_until='domcontentloaded')
        expect(second.locator('#total-current')).to_contain_text(re.compile(r'31\s500,45'))
        self.assertEqual(b.checkpoint(),old)

    def test_empty_separate_demo_hint_and_frozen_long_label_without_overflow(self):
        page=self.page(360)
        q=page.locator
        expect=browser.expect
        expect(q('#baseline-state')).to_contain_text('Учебная смета открывается отдельно')
        expect(q('#baseline-state')).to_contain_text('README')
        expect(q('#changes-filter-form')).to_be_hidden()
        expect(q('#changes-empty')).to_be_visible()
        self.assertFalse(self.app.data.exists())
        long=('МногоДлинныхСимволовВНазванииБезПробела'*4)[:120]
        q('#project-name').fill('Отдельная проверка названия')
        q('#baseline-add').press('Enter')
        line=q('#baseline-items .line-editor').first
        self.line(line,{'label':long,'unit':'fixed','quantity':'1','rate':'123.45'})
        expect(line.locator('.line-label')).to_be_visible()
        expect(line.locator('.frozen-line-name')).to_be_hidden()
        self.responds(page,'/api/baseline','PUT',q('#baseline-save'),keyboard='Enter')
        expect(q('#baseline-state')).not_to_contain_text('README')
        self.freeze(page)
        expect(q('#baseline-state')).to_be_focused()
        label=line.locator('.frozen-line-name')
        expect(label).to_be_visible()
        expect(label).to_have_text(long)
        expect(line.locator('.line-label')).to_be_hidden()
        expect(line.locator('.line-label')).to_have_value(long)
        dimensions=label.evaluate('''element => {const r=document.createRange();r.selectNodeContents(element);
          const box=element.getBoundingClientRect();return [...r.getClientRects()].every(part=>part.left>=box.left-1&&part.right<=box.right+1);}''')
        self.assertTrue(dimensions,'Frozen label clips or overflows on the small screen')
        self.fit(page,360)
