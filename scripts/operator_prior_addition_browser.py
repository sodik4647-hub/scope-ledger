import argparse
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from operator_negotiation_browser import as_money
from operator_negotiation_check import state
from operator_prior_addition_check import OLD,OLD_MENU,NEW_MENU,REQUEST,SECRET,restore_old,saved_menu
from operator_support import launched


def run(folder, executable):
    from playwright.sync_api import expect,sync_playwright
    db,old=restore_old(folder)
    with launched(db) as p,sync_playwright() as pw:
        start=state(p); _,source=saved_menu(start); sid=source['id']; origin=f'127.0.0.1:{p}'; errors=[]; foreign=[]
        bw=pw.chromium.launch(executable_path=executable,headless=True,args=['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1'])
        ctx=bw.new_context(viewport={'width':360,'height':800},locale='ru-RU',service_workers='block',accept_downloads=True)
        def guard(route):
            target=urlsplit(route.request.url)
            if target.netloc!=origin: foreign.append(route.request.url); route.abort()
            else: route.continue_()
        ctx.route('**/*',guard); page=ctx.new_page(); page.on('pageerror',lambda e: errors.append(str(e))); page.set_default_timeout(6500)
        with page.expect_response(lambda r:r.url.endswith('/api/state')): page.goto('http://'+origin+'/')
        q=page.locator; change=q('#change-dialog'); q('#change-open').click(); expect(change).to_be_visible()
        q('#change-title').fill(REQUEST); q('#change-reason').fill(SECRET)
        first=q('#change-items .line-editor').first; first.locator('.line-direction').select_option('remove')
        selector=first.locator('.line-source'); target=selector.locator(f'option[value="{sid}"]'); expect(target).to_have_count(1)
        assert target.evaluate('(o)=>o.parentElement.label')=='Принятые добавления'
        for c in start['changes']:
            if c['status']!='approved': expect(selector.locator(f'option[value="{c["items"][0]["id"]}"]')).to_have_count(0)
        selector.select_option(sid); first.locator('.line-quantity').fill('1'); expect(first.locator('.line-rate')).to_have_value('6750.45')
        q('#change-add').click(); last=q('#change-items .line-editor').last; last.locator('.line-direction').select_option('add')
        last.locator('.line-label').fill(NEW_MENU); last.locator('.line-unit').select_option('item'); last.locator('.line-quantity').fill('1'); last.locator('.line-rate').fill('4200.10')
        assert db.read_bytes()==old and state(p)==start
        with page.expect_response(lambda r:r.url.endswith('/api/changes')) as stored: q('#change-save').click()
        assert stored.value.status==200; expect(change).to_be_hidden(); proposed=state(p); newest=proposed['changes'][-1]; key=newest['id']
        assert proposed['schema']==2 and proposed['summary']['total']=='31500.45' and newest['items'][0]['addedItemId']==sid and 'baselineId' not in newest['items'][0]
        raw=db.read_bytes(); select=q(f'.change-approve[data-change-id="{key}"]'); dialog=q('#confirm-dialog'); pview=q('#confirm-preview')
        select.click(); expect(pview).to_be_visible(); expect(q('#confirm-apply')).to_be_enabled()
        assert [as_money(value) for value in pview.locator('.decision-preview-totals dd').all_text_contents()]==[as_money('31500,45'),as_money('-2550,35'),as_money('28950,10')]
        expect(pview.locator('.decision-preview-lines')).to_contain_text(OLD_MENU)
        q('#confirm-cancel').click(); expect(dialog).to_be_hidden(); assert db.read_bytes()==raw and state(p)==proposed
        select.click(); expect(q('#confirm-apply')).to_be_enabled()
        with page.expect_response(lambda r:r.url.endswith('/api/decision')) as agreed: q('#confirm-apply').click()
        assert agreed.value.status==200; expect(dialog).to_be_hidden(); changed=state(p); assert changed['summary']['total']=='28950.10'
        q('#change-open').click(); first.locator('.line-direction').select_option('remove'); expect(selector.locator(f'option[value="{sid}"]')).to_have_count(0)
        incoming=newest['items'][1]['id']; expect(selector.locator(f'option[value="{incoming}"]')).to_have_count(1); q('#change-cancel').click()
        q('#current-scope-panel > summary').click(); q('#current-scope-preview').click(); result=q('#current-scope-result')
        expect(result).to_be_visible(); expect(result).to_contain_text(NEW_MENU); expect(result).not_to_contain_text(OLD_MENU)
        with page.expect_download() as downloaded: q('#current-scope-download').click()
        text=downloaded.value.path().read_text(encoding='utf-8'); assert NEW_MENU in text and OLD_MENU not in text and SECRET not in text
        assert OLD.read_bytes()==old and state(p)==changed and not errors and not foreign,(errors,foreign)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        bw.close()
    print('PASS Chromium 360: old v1 restored, earlier accepted addition selectable, unapproved and exhausted excluded, explicit replacement updates approved-only export only after confirmation')


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--chromium'); a=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='scope-ledger-v6-ops-ui-') as name:
        folder=Path(name)/'Проверка принятого добавления'; folder.mkdir(); run(folder,a.chromium)
