"""V6 two-tab current addition selection and no stale budget write."""

from urllib.parse import urlsplit
from test_scope_browser import ScopeBrowserHarness, expect
from test_scope_added_removal_http import setup_scope, addition, remove_addition
from test_scope_http import CHANGE


class ScopeAddedRemovalBrowser(ScopeBrowserHarness):
    def open_removal(self,page,title,qty,source):
        q=page.locator
        q("#change-open").click(); expect(q("#change-dialog")).to_be_visible()
        q("#change-title").fill(title); q("#change-reason").fill(CHANGE["reason"])
        row=q("#change-items .line-editor").first
        row.locator(".line-direction").select_option("remove")
        select=row.locator(".line-source")
        expect(select.locator(f'optgroup[label="Принятые добавления"] option[value="{source}"]')).to_have_count(1)
        select.select_option(source)
        row.locator(".line-quantity").fill(qty)
        return row,select

    def test_two_tabs_compete_for_same_approved_addition_without_overdraw(self):
        frozen=setup_scope(self)
        _,_,pending=addition(self,"Черновая добавка",decision=None)
        _,_,rejected=addition(self,"Отказ от добавки",decision="rejected")
        opened,_,source=addition(self)
        first=self.page(); q=first.locator
        _,select=self.open_removal(first,"Снять первую долю","0.02",source)
        for invalid in (pending,rejected):
            expect(select.locator(f'option[value="{invalid}"]')).to_have_count(0)
        expect(select.locator(f'optgroup[label="Исходная база"] option[value="{frozen["baseline"]["items"][0]["id"]}"]')).to_have_count(1)
        with first.expect_request(lambda r:r.method=="POST" and urlsplit(r.url).path=="/api/changes") as wire:
            self.responds(first,"/api/changes","POST",q("#change-save"))
        self.assertEqual(wire.value.post_data_json["items"],[{"direction":"remove","addedItemId":source,"quantity":"0.02"}])
        expect(q("#change-dialog")).to_be_hidden()
        one=self.state()["changes"][-1]
        _,two=remove_addition(self,source,"Вторая вкладка предлагает те же доли","0.02")
        first=self.page(); q=first.locator; second=self.page()
        q(f'.change-approve[data-change-id="{two["id"]}"]').click()
        expect(q("#confirm-preview")).to_be_visible(); expect(q("#confirm-apply")).to_be_enabled()
        self.confirm_decision(second,one)
        settled=self.state(); raw=self.app.checkpoint()
        self.assertEqual(settled["summary"]["removableAdditions"][source],"0.01")
        self.responds(first,"/api/decision","POST",q("#confirm-apply"),code=409)
        expect(q("#confirm-refresh")).to_be_visible(); expect(q("#confirm-apply")).to_be_disabled()
        self.responds(first,"/api/decision/preview","POST",q("#confirm-refresh"),code=409)
        expect(q("#confirm-apply")).to_be_disabled(); expect(q("#confirm-preview")).to_be_hidden()
        self.assertEqual(self.state(),settled)
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(next(x for x in settled["changes"] if x["id"]==two["id"])["status"],"proposed")
        self.assertEqual(settled["baseline"],opened["baseline"])
        self.fit(first)

    def test_unavailable_source_keeps_drafted_text_and_never_submits_again(self):
        setup_scope(self); _,_,source=addition(self)
        _,competitor=remove_addition(self,source,"Другое согласование всего объёма","0.03")
        here=self.page(); elsewhere=self.page(); q=here.locator
        row,select=self.open_removal(here,"Набранный вручную запрос","0.02",source)
        self.confirm_decision(elsewhere,competitor)
        consumed=self.state(); raw=self.app.checkpoint()
        self.assertEqual(consumed["summary"]["removableAdditions"][source],"0.00")
        self.responds(here,"/api/changes","POST",q("#change-save"),code=409)
        expect(q("#change-dialog")).to_be_visible()
        expect(q("#change-title")).to_have_value("Набранный вручную запрос")
        expect(row.locator(".line-quantity")).to_have_value("0.02")
        option=select.locator(f'option[value="{source}"]')
        expect(option).to_have_count(1)
        self.assertTrue(option.evaluate("(option) => option.disabled"))
        outgoing=[]
        here.on("request",lambda req:outgoing.append(req.url)
                if req.method=="POST" and urlsplit(req.url).path=="/api/changes" else None)
        save=q("#change-save")
        if save.is_enabled():
            save.click()
            expect(q("#change-feedback")).to_contain_text("больше недоступна")
        self.assertEqual(outgoing,[])
        self.assertEqual(self.state(),consumed)
        self.assertEqual(self.app.checkpoint(),raw)
        self.fit(here)
