"""A prior historical comparison can never be shown as current after choices change."""

import re
from urllib.parse import urlsplit

from test_scope_browser import ScopeBrowserHarness, expect
from test_scope_compare_http import COMPARE, seed
from test_scope_http import CHANGE


class ScopeComparisonBrowser(ScopeBrowserHarness):
    def test_negative_delta_filters_only_approved_history_and_clears_after_stale_reload(self):
        frozen,first,rejected,latest,_,two=seed(self)
        page=self.page(); q=page.locator
        q("#timeline-summary").click()
        left=q("#compare-from"); right=q("#compare-to"); show=q("#compare-submit")
        results=q("#compare-result"); old=self.app.checkpoint()
        eligible={str(a["revision"]) for a in (frozen,first,latest)}
        for element in (left,right):
            values=element.locator("option").evaluate_all("(e) => e.map(option=>option.value).filter(Boolean)")
            self.assertEqual(set(values),eligible)
        left.select_option(str(first["revision"]))
        right.select_option(str(latest["revision"]))
        self.responds(page,COMPARE,"POST",show)
        expect(results).to_be_visible()
        expect(results).to_contain_text(re.compile(r"75[,.]38"))
        expect(results.locator(".compare-entry")).to_have_count(1)
        expect(results).to_contain_text(two["title"])
        expect(results).not_to_contain_text("Не принято")
        self.assertEqual(self.app.checkpoint(),old)
        self.assertEqual(self.state(),latest)
        right.select_option(str(first["revision"]))
        expect(results).to_be_hidden()
        newer=self.apply("POST","/api/changes",CHANGE | {"title":"В соседней вкладке изменилась ревизия"})
        marker=self.app.checkpoint()
        self.responds(page,COMPARE,"POST",show,code=409)
        expect(results).to_be_hidden()
        q("#reload-state").click()
        left.select_option(str(first["revision"]))
        right.select_option(str(first["revision"]))
        self.responds(page,COMPARE,"POST",show)
        expect(results).to_be_visible()
        expect(results.locator(".compare-entry")).to_have_count(0)
        self.assertEqual(self.state(),newer)
        self.assertEqual(self.app.checkpoint(),marker)
        self.fit(page)
        self.picture(page,"scope-compare-360.png")
