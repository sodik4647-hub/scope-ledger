"""The filtered work list is previewed and exported deliberately, with no stale download."""

import re
from urllib.parse import urlsplit

from test_scope_browser import ScopeBrowserHarness, expect
from test_scope_composition_http import CURRENT, CENTS, STABLE, APPROVED, PENDING, REJECTED, PRIVATE_REASON, scenario


class ScopeCompositionBrowser(ScopeBrowserHarness):
    def test_current_projection_requires_preview_and_omits_internal_text_then_stale_download_is_refused(self):
        before,second,_,_=scenario(self)
        page=self.page(); q=page.locator
        panel=q("#current-scope-panel")
        ancestor=panel.locator("xpath=ancestor::details[1]")
        if ancestor.count() and not ancestor.evaluate("n => n.open"):
            ancestor.locator(":scope > summary").click()
        if not panel.evaluate("n => n.open"):
            panel.locator(":scope > summary").click()
        anchor=q("#current-scope-preview")
        download=q("#current-scope-download")
        result=q("#current-scope-result")
        seen=[]
        page.on("request",lambda req: seen.append(req.post_data_json) if urlsplit(req.url).path==CURRENT else None)
        expect(anchor).to_be_visible()
        expect(download).to_be_disabled()
        expect(result).to_be_hidden()
        self.assertEqual(seen,[])
        snapshot=self.app.checkpoint()
        self.responds(page,CURRENT,"POST",anchor)
        expect(result).to_be_visible()
        expect(result.locator(".current-scope-row")).to_have_count(3)
        expect(result).to_contain_text(re.compile(r"22[,.]50"))
        for label in (STABLE,APPROVED,CENTS):
            expect(result).to_contain_text(label)
        for label in (PENDING,REJECTED,PRIVATE_REASON):
            expect(result).not_to_contain_text(label)
        expect(download).to_be_enabled()
        self.assertEqual(self.app.checkpoint(),snapshot)
        with page.expect_download() as completed:
            download.click()
        self.assertEqual(completed.value.suggested_filename,"scope-ledger-current-scope.md")
        markdown=completed.value.path().read_text(encoding="utf-8-sig")
        for label in (STABLE,APPROVED,CENTS):
            self.assertIn(label,markdown)
        for label in (PENDING,REJECTED,PRIVATE_REASON):
            self.assertNotIn(label,markdown)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),snapshot)
        self.assertEqual([request["format"] for request in seen],["json","markdown"])
        resulting=self.apply("POST","/api/decision",{"id":second["id"],"status":"approved"})
        unchanged=self.app.checkpoint()
        downloads=[]
        page.on("download",lambda event:downloads.append(event))
        self.responds(page,CURRENT,"POST",download,code=409)
        expect(download).to_be_disabled()
        expect(result).to_be_hidden()
        self.assertEqual(downloads,[])
        self.assertEqual(self.state(),resulting)
        self.assertEqual(self.app.checkpoint(),unchanged)
        if not anchor.is_enabled():
            q("#reload-state").click()
        self.responds(page,CURRENT,"POST",anchor)
        expect(result.locator(".current-scope-row")).to_have_count(2)
        expect(result).not_to_contain_text(CENTS)
        expect(result).to_contain_text(re.compile(r"22[,.]49"))
        self.assertEqual(self.app.checkpoint(),unchanged)
        self.fit(page)
        self.picture(page,"scope-current-composition-360.png")
