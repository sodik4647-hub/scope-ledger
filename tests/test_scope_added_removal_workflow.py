"""Workflow regression for explicitly removing accepted add-lines from a local scope."""

import re
from urllib.parse import urlsplit

import test_scope_browser as browser


class ScopeAddedRemovalWorkflow(browser.ScopeBrowserHarness):
    def add_request(self,page,title,quantity='1',rate='99.00'):
        q=page.locator
        q('#change-open').press('Enter')
        q('#change-title').fill(title)
        q('#change-reason').fill('Внутренняя причина: вымышленная локальная смета.')
        self.line(q('#change-items .line-editor').first,{
            'label':title+' — позиция','unit':'hour','quantity':quantity,'rate':rate,
        })
        self.responds(page,'/api/changes','POST',q('#change-save'),keyboard='Enter')
        browser.expect(q('#change-dialog')).to_be_hidden()
        return self.state()['changes'][-1]

    def start_removal(self,page,title,source,quantity):
        q=page.locator
        q('#change-open').press('Enter')
        q('#change-title').fill(title)
        q('#change-reason').fill('Внутренняя причина: сокращён согласованный объём.')
        row=q('#change-items .line-editor').first
        row.locator('.line-direction').select_option('remove')
        row.locator('.line-source').select_option(source)
        row.locator('.line-quantity').fill(quantity)
        browser.expect(row.locator('.line-rate')).to_have_value('0.50')
        browser.expect(row.locator('.line-rate')).to_be_disabled()
        return row

    def open_exact(self,page,change_id,delta,quantity):
        q=page.locator
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/decision/preview') as exact:
            q(f'.change-approve[data-change-id="{change_id}"]').press('Enter')
        self.assertEqual(exact.value.status,200)
        data=exact.value.json()['preview']
        self.assertEqual(data['changeAmount'],delta)
        browser.expect(q('.decision-preview-lines')).to_contain_text('Согласованное уточнение — позиция')
        browser.expect(q('.decision-preview-residual')).to_contain_text(quantity)

    def test_partial_full_and_stale_draft_preserve_original_baseline(self):
        first=self.page(360)
        self.baseline(first)
        self.freeze(first)
        baseline=self.state()['baseline']
        accepted=self.add_request(first,'Согласованное уточнение','0.02','0.50')
        pending=self.add_request(first,'Открытая заявка')
        rejected=self.add_request(first,'Отклонённая заявка')
        self.confirm_decision(first,rejected,approved=False)
        self.confirm_decision(first,accepted)
        source=accepted['items'][0]['id']
        approved_state=self.state()
        self.assertEqual(approved_state['summary']['total'],'155.63')
        self.assertEqual(approved_state['summary']['removableAdditions'],{source:'0.02'})

        stale=self.page(360)
        stale_row=self.start_removal(stale,'Снять ограниченную работу',source,'0.02')
        stale_select=stale_row.locator('.line-source')
        expect=browser.expect
        expect(stale_select.locator('optgroup[label="Принятые добавления"] option')).to_have_count(1)
        expect(stale_select.locator('optgroup[label="Исходная база"] option')).to_have_count(2)
        expect(stale_select.locator(f'option[value="{pending["items"][0]["id"]}"]')).to_have_count(0)
        expect(stale_select.locator(f'option[value="{rejected["items"][0]["id"]}"]')).to_have_count(0)
        expect(stale_row.locator('.line-source-detail')).to_contain_text('Остаток: 0.02 ч')
        before=self.app.checkpoint()
        self.start_removal(first,'Частично снять уточнение',source,'0.01')
        self.assertEqual(self.app.checkpoint(),before)
        self.responds(first,'/api/changes','POST',first.locator('#change-save'),keyboard='Enter')
        partial=self.state()['changes'][-1]
        self.assertEqual(partial['items'][0]['addedItemId'],source)
        self.assertNotIn('baselineId',partial['items'][0])
        self.assertEqual(self.state()['summary']['removableAdditions'][source],'0.02')
        before_preview=self.app.checkpoint()
        self.open_exact(first,partial['id'],'0.00','0.01 ч')
        self.assertEqual(self.app.checkpoint(),before_preview)
        self.responds(first,'/api/decision','POST',first.locator('#confirm-apply'),keyboard='Enter')
        expect(first.locator('#confirm-dialog')).to_be_hidden()
        partial_state=self.state()
        self.assertEqual(partial_state['summary']['total'],'155.63')
        self.assertEqual(partial_state['summary']['removableAdditions'][source],'0.01')
        data=self.call('POST','/api/scope/current',{'revision':partial_state['revision']})['composition']
        entry=next(row for row in data['items'] if row['id']==source)
        self.assertEqual((entry['source'],entry['quantity'],entry['rate'],entry['amount']),
                         ('approved-addition','0.01','0.50','0.01'))
        parked=self.start_removal(first,'Ещё одна попытка снять остаток',source,'0.01')

        self.responds(stale,'/api/changes','POST',stale.locator('#change-save'),code=409,keyboard='Enter')
        expect(stale.locator('#change-feedback')).to_contain_text('Ввод сохранён')
        expect(stale.locator('#change-title')).to_have_value('Снять ограниченную работу')
        expect(stale_row.locator('.line-quantity')).to_have_value('0.02')
        expect(stale_select).to_have_value(source)
        expect(stale_row.locator('.line-source-detail')).to_contain_text('Остаток: 0.01 ч')
        before_retry=self.app.checkpoint()
        stale.locator('#change-save').press('Enter')
        expect(stale.locator('#change-feedback')).to_contain_text('Уменьшите количество')
        self.assertEqual(self.app.checkpoint(),before_retry)
        stale_row.locator('.line-quantity').fill('0.01')
        self.responds(stale,'/api/changes','POST',stale.locator('#change-save'),keyboard='Enter')
        complete=self.state()['changes'][-1]
        self.open_exact(stale,complete['id'],'-0.01','0.00 ч')
        self.responds(stale,'/api/decision','POST',stale.locator('#confirm-apply'),keyboard='Enter')
        expect(stale.locator('#confirm-dialog')).to_be_hidden()
        expect(stale.locator('#total-current')).to_contain_text(re.compile(r'155,62'))
        after=self.state()
        self.assertEqual(after['summary']['removableAdditions'][source],'0.00')
        self.assertEqual(after['baseline'],baseline)
        data=self.call('POST','/api/scope/current',{'revision':after['revision']})['composition']
        self.assertEqual(data['total'],'155.62')
        self.assertFalse(any(row['id']==source for row in data['items']))
        expect(stale.locator('.change-line-title').filter(has_text='принятое добавление')).to_have_count(2)
        stale.locator('#change-open').press('Enter')
        stale.locator('#change-items .line-direction').first.select_option('remove')
        expect(stale.locator(f'.line-source option[value="{source}"]')).to_have_count(0)
        expect(stale.locator('.line-source optgroup[label="Принятые добавления"]')).to_have_count(0)
        stale.keyboard.press('Escape')
        self.fit(stale,360)

        self.responds(first,'/api/changes','POST',first.locator('#change-save'),code=409,keyboard='Enter')
        expect(first.locator('#change-feedback')).to_contain_text('Ввод сохранён')
        expect(parked.locator('.line-source')).to_have_value(source)
        expect(parked.locator(f'option[value="{source}"]')).to_have_attribute('disabled','')
        expect(parked.locator('.line-quantity')).to_have_value('0.01')
        expect(parked.locator('.line-source-detail')).to_contain_text('Недоступно')
        first.locator('#change-save').press('Enter')
        expect(first.locator('#change-feedback')).to_contain_text('больше недоступна')
        self.assertEqual(self.state(),after)
        first.keyboard.press('Escape')
        first.locator('#change-open').press('Enter')
        expect(first.locator('#change-title')).to_have_value('Ещё одна попытка снять остаток')
        expect(parked.locator('.line-source')).to_have_value(source)
