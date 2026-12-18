"""Focused browser interactions on ordinary, synthetic Scope Ledger scenarios."""
from urllib.parse import urlsplit

import test_scope_browser as browser
from test_scope_http import CHANGE, BASELINE


class ScopeInteractions(browser.ScopeBrowserHarness):
    def test_baseline_two_tabs_preserve_and_merge_unedited_fields_before_freeze(self):
        first=self.page()
        self.baseline(first)
        stale=self.page()
        expect=browser.expect
        local=stale.locator("#baseline-items .line-editor")
        remote=first.locator("#baseline-items .line-editor")
        local.first.locator(".line-quantity").fill("3.25")
        remote.nth(1).locator(".line-label").fill("Другое название из первой вкладки")
        self.responds(first,"/api/baseline","PUT",first.locator("#baseline-save"))
        before=self.state()
        self.responds(stale,"/api/baseline","PUT",stale.locator("#baseline-save"),code=409)
        expect(stale.locator("#baseline-recheck")).to_be_visible()
        expect(local.first.locator(".line-quantity")).to_have_value("3.25")
        expect(local.nth(1).locator(".line-label")).to_have_value(BASELINE["items"][1]["label"])
        expect(stale.locator("#baseline-save")).to_be_disabled()
        stale.locator("#baseline-recheck").press("Enter")
        expect(local.nth(1).locator(".line-label")).to_have_value("Другое название из первой вкладки")
        expect(local.first.locator(".line-quantity")).to_have_value("3.25")
        self.assertEqual(self.state(),before)
        expect(stale.locator("#baseline-freeze")).to_be_disabled()
        self.responds(stale,"/api/baseline","PUT",stale.locator("#baseline-save"))
        expect(stale.locator("#baseline-save")).to_be_disabled()
        self.assertEqual(self.state()["baseline"]["items"][0]["quantity"],"3.25")
        self.assertEqual(self.state()["baseline"]["items"][1]["label"],"Другое название из первой вкладки")
        stale.locator("#baseline-freeze").press("Enter")
        expect(stale.locator("#confirm-cancel")).to_be_focused()
        current=self.state()
        expect(stale.locator("#confirm-summary")).to_contain_text(f'Ревизия {current["revision"]}')
        stale.keyboard.press("Escape")
        expect(stale.locator("#confirm-dialog")).to_be_hidden()
        self.assertEqual(self.state(),current)

    def test_genuine_lost_change_response_is_checked_without_second_write(self):
        page=self.page()
        self.baseline(page)
        self.freeze(page)
        expect=browser.expect
        page.locator("#change-open").click()
        page.locator("#change-title").fill("Запрос с потерянным ответом")
        page.locator("#change-reason").fill("Вымышленная локальная проверка")
        self.line(page.locator("#change-items .line-editor").first,CHANGE["items"][0])

        def lose_after_save(route):
            response=route.fetch()
            self.assertEqual(response.status,200)
            route.abort()

        posted=[]
        page.on("request",lambda req:posted.append(req.url) if req.method=="POST" and urlsplit(req.url).path=="/api/changes" else None)
        page.route("**/api/changes",lose_after_save,times=1)
        save=page.locator("#change-save")
        save.click()
        expect(save).to_have_text("Проверить сохранение")
        expect(page.locator("#change-feedback")).to_contain_text("Ответ сервера потерян")
        self.assertEqual(len(self.state()["changes"]),1)
        with page.expect_response(lambda response:urlsplit(response.url).path=="/api/state"):
            save.click()
        expect(page.locator("#change-dialog")).to_be_hidden()
        expect(page.locator("#status-bar")).to_contain_text("Повторно не добавлял")
        self.assertEqual(len(posted),1)
        self.assertEqual(len(self.state()["changes"]),1)

    def test_exact_half_cent_approval_preview_is_read_only_until_explicit_commit(self):
        page=self.page(360)
        q=page.locator
        expect=browser.expect
        q("#project-name").fill("Округление на копейку")
        q("#baseline-add").click()
        line=q("#baseline-items .line-editor").first
        self.line(line,{"label":"Час разметки","unit":"hour","quantity":"1","rate":"0,01"})
        self.responds(page,"/api/baseline","PUT",q("#baseline-save"))
        expect(q("#total-baseline")).to_contain_text("0,01")
        self.freeze(page)
        q("#change-open").click()
        q("#change-title").fill("Снять половину часа")
        q("#change-reason").fill("Вымышленная проверка округления остатка")
        row=q("#change-items .line-editor").first
        row.locator(".line-direction").select_option("remove")
        baseline_id=self.state()["baseline"]["items"][0]["id"]
        row.locator(".line-source").select_option(baseline_id)
        row.locator(".line-quantity").fill("0,50")
        expect(row.locator(".line-rate")).to_be_disabled()
        self.responds(page,"/api/changes","POST",q("#change-save"))
        expect(q("#change-dialog")).to_be_hidden()
        before=self.state()
        saved=self.app.checkpoint()
        self.assertEqual(before["summary"]["pending"],"-0.01")
        with page.expect_response(lambda response:urlsplit(response.url).path=="/api/decision/preview") as preview:
            q(".change-approve").click()
        self.assertEqual(preview.value.status,200)
        exact=preview.value.json()["preview"]
        self.assertEqual((exact["currentTotal"],exact["changeAmount"],exact["nextTotal"]),("0.01","0.00","0.01"))
        expect(q("#confirm-preview")).to_contain_text("Точное изменение")
        expect(q("#confirm-preview")).to_contain_text("0,00")
        expect(q("#confirm-preview")).to_contain_text("После согласования")
        self.assertEqual(self.app.checkpoint(),saved)
        self.assertEqual(self.state(),before)
        self.responds(page,"/api/decision","POST",q("#confirm-apply"),keyboard="Enter")
        expect(q("#confirm-dialog")).to_be_hidden()
        final=self.state()
        self.assertEqual(final["changes"][0]["status"],"approved")
        self.assertEqual(final["summary"]["total"],"0.01")
        self.assertEqual(final["summary"]["approved"],"0.00")
        self.fit(page)

    def test_delayed_approval_preview_is_cancelled_without_enabling_a_new_dialog(self):
        page=self.page()
        q=page.locator
        expect=browser.expect
        self.baseline(page)
        self.freeze(page)
        origin=self.propose(page,title="Вымышленный запрос для отмены")
        pending=[]
        page.route("**/api/decision/preview",lambda route:pending.append(route),times=1)
        q(".change-approve").click()
        expect(q("#confirm-apply")).to_be_disabled()
        expect(q("#confirm-feedback")).to_contain_text("без записи")
        before=self.state()
        q("#confirm-cancel").press("Enter")
        expect(q("#confirm-dialog")).to_be_hidden()
        self.assertEqual(len(pending),1)
        from playwright.sync_api import Error as PlaywrightError
        try:
            pending[0].fulfill(json={"revision":before["revision"],"preview":{
                "id":origin["id"],"changeAmount":"70.00","currentTotal":"1.00","nextTotal":"71.00"
            }})
        except PlaywrightError:
            pass
        q(".change-reject").click()
        expect(q("#confirm-dialog")).to_be_visible()
        expect(q("#confirm-preview")).to_be_hidden()
        expect(q("#confirm-apply")).to_have_text("Отклонить")
        q("#confirm-cancel").click()
        self.assertEqual(self.state(),before)

    def test_compare_agreed_revisions_skips_rejection_and_cancels_stale_view(self):
        page=self.page(360)
        q=page.locator
        expect=browser.expect
        self.baseline(page);self.freeze(page)
        frozen=self.state()["revision"]
        rejected=self.propose(page,title="Сезонная работа не согласована")
        self.confirm_decision(page,rejected,approved=False)
        accepted=self.propose(page,title="Принятый объём")
        self.confirm_decision(page,accepted)
        decided=self.state()["revision"]
        before=self.app.checkpoint()
        q("#timeline-summary").press("Enter")
        expect(q("#compare-from option")).to_have_count(2)
        q("#compare-from").select_option(str(frozen))
        q("#compare-to").select_option(str(decided))
        with page.expect_response(lambda response:urlsplit(response.url).path=="/api/history/compare") as result:
            q("#compare-submit").press("Enter")
        self.assertEqual(result.value.status,200)
        report=result.value.json()["comparison"]
        self.assertEqual((report["from"]["revision"],report["to"]["revision"]),(frozen,decided))
        expect(q("#compare-result")).to_contain_text("Принятый объём")
        expect(q("#compare-result")).not_to_contain_text("Сезонная работа не согласована")
        self.assertEqual(self.app.checkpoint(),before)
        q("#compare-from").select_option(str(decided))
        q("#compare-to").select_option(str(frozen))
        expect(q("#compare-result")).to_be_hidden()
        expect(q("#compare-submit")).to_be_disabled()
        expect(q("#compare-feedback")).to_contain_text("не должна быть позже")
        q("#compare-from").select_option(str(frozen))
        expect(q("#compare-submit")).to_be_enabled()
        waiting=[]
        page.route("**/api/history/compare",lambda route:waiting.append(route),times=1)
        q("#compare-submit").press("Enter")
        expect(q("#compare-feedback")).to_contain_text("без записи")
        q("#compare-to").select_option(str(decided))
        expect(q("#compare-result")).to_be_hidden()
        self.assertEqual(len(waiting),1)
        from playwright.sync_api import Error as PlaywrightError
        try:
            waiting[0].fulfill(json=result.value.json())
        except PlaywrightError:
            pass
        expect(q("#compare-result")).to_be_hidden()
        self.assertEqual(self.app.checkpoint(),before)
        self.fit(page)

    def test_clean_current_scope_download_and_stale_guard_never_include_private_requests(self):
        page=self.page(360)
        q=page.locator
        expect=browser.expect
        self.baseline(page);self.freeze(page)
        initial=self.state()["baseline"]["items"][0]
        changed=self.apply("POST","/api/changes",{
            "title":"Одобренная внутренняя причина не для состава",
            "reason":"Этот комментарий не должен попасть в чистую выгрузку",
            "items":[{"direction":"remove","baselineId":initial["id"],"quantity":initial["quantity"]},
                {"direction":"add","label":"Новое согласованное действие","unit":"item","quantity":"1","rate":"42.35"}]
        })["changes"][-1]
        self.apply("POST","/api/decision",{"id":changed["id"],"status":"approved"})
        self.apply("POST","/api/changes",{
            **CHANGE,"title":"Секрет незавершённого запроса",
            "items":[{"direction":"add","label":"Ещё не одобренная работа","unit":"item","quantity":"1","rate":"2.00"}]
        })
        page.locator("#reload-state").click()
        expect(page.locator("#changes-list .change-card")).to_have_count(2)
        q("a[data-open-panel='current-scope-panel']").press("Enter")
        expect(q("#current-scope-summary")).to_be_focused()
        expect(q("#current-scope-preview")).to_be_visible()
        expect(q("#current-scope-download")).to_be_disabled()
        before=self.app.checkpoint()
        q("#current-scope-preview").press("Enter")
        expect(q("#current-scope-result")).to_contain_text("Новое согласованное действие")
        expect(q("#current-scope-result")).not_to_contain_text(initial["label"])
        expect(q("#current-scope-result")).not_to_contain_text("Секрет незавершённого запроса")
        expect(q("#current-scope-result")).not_to_contain_text("Этот комментарий")
        with page.expect_download() as downloaded:
            q("#current-scope-download").press("Enter")
        self.assertEqual(downloaded.value.suggested_filename,"scope-ledger-current-scope.md")
        text=downloaded.value.path().read_text()
        self.assertIn("Новое согласованное действие",text)
        self.assertNotIn("Этот комментарий",text)
        self.assertNotIn("Ещё не одобренная работа",text)
        self.assertEqual(self.app.checkpoint(),before)

        self.apply("POST","/api/changes",{**CHANGE,"title":"Поздний независимый запрос"})
        after=self.app.checkpoint()
        more=[]
        page.on("download",lambda transfer:more.append(transfer))
        with page.expect_response(lambda response:urlsplit(response.url).path=="/api/scope/current") as stale:
            q("#current-scope-download").press("Enter")
        self.assertEqual(stale.value.status,409)
        expect(q("#current-scope-feedback")).to_contain_text("Файл не создан")
        expect(q("#current-scope-result")).to_be_hidden()
        self.assertEqual(more,[])
        self.assertEqual(self.app.checkpoint(),after)
        self.fit(page)
