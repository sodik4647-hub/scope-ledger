"""Checked arithmetic in the confirmation screen, including stale review state."""

import re
from urllib.parse import urlsplit

from test_scope_browser import ScopeBrowserHarness, expect
from test_scope_http import CHANGE
from test_scope_preview_http import PREVIEW, DECIDE


class ScopeDecisionPreviewBrowser(ScopeBrowserHarness):
    def test_delayed_preview_keeps_approve_disabled_then_stale_requires_another_review(self):
        page=self.page(); q=page.locator
        self.baseline(page); self.freeze(page)
        change=self.propose(page)
        original=self.state(); original_file=self.app.checkpoint()
        queued=[]
        def hold_preview(route):
            queued.append(route)
        endpoint="**/api/decision/preview"
        page.route(endpoint,hold_preview)
        with page.expect_request(lambda r:urlsplit(r.url).path==PREVIEW):
            q(f'.change-approve[data-change-id="{change["id"]}"]').click()
        expect(q("#confirm-dialog")).to_be_visible()
        expect(q("#confirm-apply")).to_be_disabled()
        self.assertEqual(self.state(),original)
        self.assertEqual(self.app.checkpoint(),original_file)
        latest=self.apply("POST","/api/changes",CHANGE | {"title":"Примечание из другой вкладки"})
        durable=self.app.checkpoint()
        self.assertEqual(len(queued),1)
        with page.expect_response(lambda r:urlsplit(r.url).path==PREVIEW) as response:
            queued[0].continue_()
        self.assertEqual(response.value.status,409)
        expect(q("#confirm-apply")).to_be_disabled()
        expect(q("#confirm-refresh")).to_be_visible()
        self.assertEqual(self.state(),latest)
        self.assertEqual(self.app.checkpoint(),durable)
        page.unroute(endpoint,hold_preview)
        self.responds(page,PREVIEW,"POST",q("#confirm-refresh"))
        expect(q("#confirm-preview")).to_be_visible()
        expect(q(".decision-preview-totals")).to_contain_text(re.compile(r"166[,.]23"))
        expect(q(".decision-preview-lines")).to_contain_text(CHANGE["items"][0]["label"])
        expect(q("#confirm-apply")).to_be_enabled()
        self.assertEqual(self.state(),latest)
        self.assertEqual(self.app.checkpoint(),durable)
        self.responds(page,DECIDE,"POST",q("#confirm-apply"))
        expect(q("#confirm-dialog")).to_be_hidden()
        result=self.state()
        self.assertEqual(result["summary"]["total"],"166.23")
        self.assertEqual([item["status"] for item in result["changes"]],["approved","proposed"])
        self.assertEqual(result["baseline"],original["baseline"])
        self.fit(page)
