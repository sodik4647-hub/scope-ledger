"""Real Scope Ledger browser flows, with synthetic records and a strictly local origin."""

import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit
import unittest

from scope_qa_support import ScopeCase
from test_scope_http import BASELINE, CHANGE

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    expect=sync_playwright=None


class ScopeBrowserHarness(ScopeCase):
    @classmethod
    def setUpClass(cls):
        required=os.environ.get("SL_REQUIRE_BROWSER")=="1"
        if sync_playwright is None:
            if required:
                raise RuntimeError("Scope Ledger browser testing requires Playwright")
            raise unittest.SkipTest("Playwright is unavailable; core checks still run")
        runner=sync_playwright().start()
        cls.addClassCleanup(runner.stop)
        explicit=os.environ.get("SL_CHROMIUM")
        discovered=next((binary for name in ("chromium","chromium-browser","google-chrome")
                         if (binary:=shutil.which(name))),None)
        failure=None
        for engine in [explicit] if explicit else list(dict.fromkeys([discovered,None])):
            try:
                cls.browser=runner.chromium.launch(
                    executable_path=engine,headless=True,args=[
                        "--disable-background-networking","--no-proxy-server",
                        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
                    ],
                )
                cls.addClassCleanup(cls.browser.close)
                return
            except Exception as error:
                failure=error
        if required or explicit:
            raise RuntimeError("No functioning Chromium for Scope Ledger") from failure
        raise unittest.SkipTest("No local Chromium binary; configure SL_CHROMIUM")

    def setUp(self):
        super().setUp()
        self.outside=[]
        self.errors=[]
        self.addCleanup(self.assertEqual,self.outside,[],"Outside-origin request blocked")
        self.addCleanup(self.assertEqual,self.errors,[],"Unhandled browser-side error")

    def page(self,width=360,js=True):
        context=self.browser.new_context(
            viewport={"width":width,"height":800},locale="ru-RU",java_script_enabled=js,
            accept_downloads=True, service_workers="block",
        )
        self.addCleanup(context.close)
        origin=urlsplit(self.app.origin)
        def local(route):
            url=urlsplit(route.request.url)
            if (url.scheme,url.netloc)!=(origin.scheme,origin.netloc):
                self.outside.append(route.request.url)
                route.abort("blockedbyclient")
            else:
                route.continue_()
        context.route("**/*",local)
        page=context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror",lambda error:self.errors.append(str(error)))
        if js:
            with page.expect_response(lambda r:urlsplit(r.url).path=="/api/state") as loaded:
                page.goto(self.app.origin,wait_until="domcontentloaded")
            self.assertEqual(loaded.value.status,200)
            expect(page.locator("#project-name")).to_be_visible()
        else:
            page.goto(self.app.origin,wait_until="domcontentloaded")
        return page

    def responds(self,page,path,method,button,*,code=200,keyboard=None):
        with page.expect_response(lambda r:urlsplit(r.url).path==path and r.request.method==method) as saved:
            if keyboard is None:
                button.click()
            else:
                button.press(keyboard)
        self.assertEqual(saved.value.status,code)

    def line(self, row, details):
        row.locator(".line-label").fill(details["label"])
        row.locator(".line-unit").select_option(details["unit"])
        row.locator(".line-quantity").fill(details["quantity"])
        row.locator(".line-rate").fill(details["rate"])

    def baseline(self,page):
        q=page.locator
        q("#project-name").fill(BASELINE["name"])
        q("#project-currency").select_option(BASELINE["currency"])
        rows=q("#baseline-items .line-editor")
        for i,details in enumerate(BASELINE["items"]):
            if rows.count()<=i:
                q("#baseline-add").click()
            self.line(rows.nth(i),details)
        self.responds(page,"/api/baseline","PUT",q("#baseline-save"))
        expect(q("#total-baseline")).to_contain_text(re.compile(r"155[,.]62"))

    def freeze(self,page):
        q=page.locator
        q("#baseline-freeze").click()
        expect(q("#confirm-dialog")).to_be_visible()
        self.responds(page,"/api/freeze","POST",q("#confirm-apply"))
        expect(q("#confirm-dialog")).to_be_hidden()
        self.assertTrue(self.state()["baseline"]["frozen"])

    def propose(self,page,title=CHANGE["title"]):
        q=page.locator
        q("#change-open").click()
        expect(q("#change-dialog")).to_be_visible()
        q("#change-title").fill(title)
        q("#change-reason").fill(CHANGE["reason"])
        rows=q("#change-items .line-editor")
        if rows.count()==0:
            q("#change-add").click()
        self.line(rows.first,CHANGE["items"][0])
        self.responds(page,"/api/changes","POST",q("#change-save"))
        expect(q("#change-dialog")).to_be_hidden()
        return self.state()["changes"][-1]

    def confirm_decision(self,page,change,approved=True,cancel=False):
        q=page.locator
        kind="approve" if approved else "reject"
        q(f'.change-{kind}[data-change-id="{change["id"]}"]').click()
        expect(q("#confirm-dialog")).to_be_visible()
        if cancel:
            page.keyboard.press("Escape")
        else:
            self.responds(page,"/api/decision","POST",q("#confirm-apply"))
        expect(q("#confirm-dialog")).to_be_hidden()

    def fit(self,page,width=360):
        actual=page.evaluate("""() => [innerWidth,document.documentElement.clientWidth,
            document.documentElement.scrollWidth,document.body.scrollWidth]""")
        self.assertEqual(actual[0],width,actual)
        self.assertLessEqual(max(actual[2:]),actual[1]+1,actual)

    def picture(self,page,filename):
        if dest:=os.environ.get("SL_SCREENSHOTS"):
            target=Path(dest)
            target.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(target/filename),full_page=True,animations="disabled")


class ScopeNegotiationBrowser(ScopeBrowserHarness):
    def test_mobile_keyboard_freeze_cancel_then_approve_and_reject_with_read_only_downloads(self):
        page=self.page(); q=page.locator
        self.baseline(page)
        original=self.state(); original_file=self.app.checkpoint()
        q("#baseline-freeze").focus()
        q("#baseline-freeze").press("Enter")
        expect(q("#confirm-dialog")).to_be_visible()
        q("#confirm-cancel").press("Enter")
        expect(q("#confirm-dialog")).to_be_hidden()
        self.assertEqual(self.state(),original)
        self.assertEqual(self.app.checkpoint(),original_file)
        self.freeze(page)
        frozen=self.state()["baseline"]
        first=self.propose(page)
        second=self.propose(page,title="Непринятая сезонная страница")
        before=self.state(); before_file=self.app.checkpoint()
        self.confirm_decision(page,first,cancel=True)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),before_file)
        self.confirm_decision(page,first)
        self.confirm_decision(page,second,approved=False)
        final=self.state(); recorded=self.app.checkpoint()
        self.assertEqual([x["status"] for x in final["changes"]],["approved","rejected"])
        self.assertEqual(final["baseline"],frozen)
        expect(q("#total-current")).to_contain_text(re.compile(r"166[,.]23"))
        expect(q("#total-approved")).to_contain_text(re.compile(r"10[,.]61"))
        expect(q("#total-rejected")).to_contain_text(re.compile(r"10[,.]61"))
        q("#timeline-summary").click()
        expect(q("#timeline-list")).to_be_visible()
        q("#files-summary").click()
        with page.expect_download() as md:
            q("#export-md").click()
        self.assertTrue(md.value.suggested_filename.endswith(".md"))
        self.assertIn(CHANGE["title"],md.value.path().read_text(encoding="utf-8-sig"))
        with page.expect_download() as backup:
            q("#download-backup").click()
        self.assertTrue(backup.value.suggested_filename.endswith(".json"))
        self.assertEqual(json.loads(backup.value.path().read_bytes())["changes"],final["changes"])
        self.assertEqual(self.app.checkpoint(),recorded)
        self.fit(page)
        self.picture(page,"scope-mobile-negotiation.png")

    def test_declining_new_change_and_desktop_views_keep_local_state(self):
        page=self.page(1366); q=page.locator
        self.baseline(page); self.freeze(page)
        before=self.state(); raw=self.app.checkpoint()
        q("#change-open").click()
        expect(q("#change-dialog")).to_be_visible()
        q("#change-title").fill("Не записываемый черновик")
        q("#change-cancel").press("Enter")
        expect(q("#change-dialog")).to_be_hidden()
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),raw)
        self.fit(page,1366)
        self.picture(page,"scope-desktop-frozen.png")

    def test_two_tabs_know_only_authoritative_decision_without_rewriting_baseline(self):
        first=self.page(); self.baseline(first); self.freeze(first)
        change=self.propose(first)
        second=self.page()
        q=second.locator
        q(f'.change-reject[data-change-id="{change["id"]}"]').click()
        expect(q("#confirm-dialog")).to_be_visible()
        self.confirm_decision(first,change)
        saved=self.state(); raw=self.app.checkpoint()
        self.responds(second,"/api/decision","POST",q("#confirm-apply"),code=409)
        self.assertEqual(self.state(),saved)
        self.assertEqual(self.app.checkpoint(),raw)
        if q("#confirm-dialog").is_visible():
            second.keyboard.press("Escape")
        q("#reload-state").click()
        expect(q(f'.change-reject[data-change-id="{change["id"]}"]')).to_have_count(0)
        self.fit(second)


if __name__=="__main__":
    unittest.main()
