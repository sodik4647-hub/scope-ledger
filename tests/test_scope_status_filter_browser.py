"""The client-only status filter stays local and does not change ledger order."""

import re
from urllib.parse import urlsplit

from test_scope_browser import ScopeBrowserHarness, expect
from test_scope_http import BASELINE, CHANGE


def seed(case, decisions):
    case.apply("PUT","/api/baseline",BASELINE)
    case.apply("POST","/api/freeze")
    items=[]
    for index,status in enumerate(decisions):
        change=case.apply("POST","/api/changes",CHANGE | {"title":f"Учебная заявка {index+1}"})["changes"][-1]
        items.append(change)
        if status:
            case.apply("POST","/api/decision",{"id":change["id"],"status":status})
    return items


class ScopeStatusFilterBrowser(ScopeBrowserHarness):
    def filter_controls(self,page):
        q=page.locator
        filters=q("#changes-filter")
        ancestor=filters.locator("xpath=ancestor::details[1]")
        if ancestor.count() and not ancestor.evaluate("node=>node.open"):
            ancestor.locator(":scope > summary").click()
        expect(filters).to_be_visible()
        return filters,q("#changes-list > li"),q("#changes-count")

    def shown_in_order(self, rows, ordered_titles):
        expect(rows).to_have_count(len(ordered_titles))
        for idx,title in enumerate(ordered_titles):
            expect(rows.nth(idx)).to_contain_text(title)

    def test_native_filter_keyboard_transitions_keep_source_order_and_never_touch_http_state(self):
        example=seed(self,[None,"approved","rejected",None,"approved"])
        page=self.page(); q=page.locator
        filters,rows,count=self.filter_controls(page)
        names=[c["title"] for c in example]
        self.shown_in_order(rows,names)
        expect(filters).to_have_value("")
        before=self.state(); raw=self.app.checkpoint(); calls=[]
        page.on("request",lambda r:calls.append(urlsplit(r.url).path) if urlsplit(r.url).path.startswith("/api/") else None)
        filters.focus()
        filters.press("ArrowDown")
        expect(filters).to_have_value("proposed")
        self.shown_in_order(rows,[names[0],names[3]])
        expect(count).to_contain_text(re.compile(r"2\s+из\s+5"))
        filters.select_option("approved")
        self.shown_in_order(rows,[names[1],names[4]])
        filters.select_option("rejected")
        self.shown_in_order(rows,[names[2]])
        expect(count).to_contain_text(re.compile(r"1\s+из\s+5"))
        filters.select_option("")
        self.shown_in_order(rows,names)
        expect(q("#changes-filter-empty")).to_be_hidden()
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(self.state(),before)
        self.assertEqual(calls,[])
        self.fit(page)

    def test_filter_empty_then_approval_of_last_pending_removes_it_and_leaves_usable_focus(self):
        pending,already=seed(self,[None,"approved"])
        page=self.page(); q=page.locator
        filters,rows,count=self.filter_controls(page)
        before=self.state(); raw=self.app.checkpoint()
        filters.select_option("rejected")
        expect(rows).to_have_count(0)
        expect(q("#changes-filter-empty")).to_be_visible()
        expect(q("#changes-empty")).to_be_hidden()
        expect(count).to_contain_text(re.compile(r"0\s+из\s+2"))
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),raw)
        filters.select_option("proposed")
        self.shown_in_order(rows,[pending["title"]])
        self.confirm_decision(page,pending)
        expect(rows).to_have_count(0)
        expect(q("#changes-filter-empty")).to_be_visible()
        expect(filters).to_have_value("proposed")
        expect(count).to_contain_text(re.compile(r"0\s+из\s+2"))
        expect(filters).to_be_focused()
        filters.select_option("approved")
        self.shown_in_order(rows,[pending["title"],already["title"]])
        final=self.state()
        self.assertEqual(final["revision"],before["revision"]+1)
        self.assertEqual(final["baseline"],before["baseline"])
        self.fit(page)
