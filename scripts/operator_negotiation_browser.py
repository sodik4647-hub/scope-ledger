"""A freelancer's actual Scope Ledger workflow in a narrow browser viewport."""

import argparse
from decimal import Decimal as D
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from operator_negotiation_check import state
from operator_support import DEMO, launched


def as_money(text):
    return D(re.sub(r'[^0-9.,+\-]', '', text.replace('−', '-')).replace(',', '.'))


def walk(folder, executable, screenshots=None):
    from playwright.sync_api import expect, sync_playwright

    workspace = folder/'Смета кафе — браузер.json'
    with launched(workspace) as port, sync_playwright() as pw:
        origin=f'127.0.0.1:{port}'; off_origin=[]; errors=[]
        chromium = pw.chromium.launch(executable_path=executable, headless=True, args=[
            '--disable-background-networking','--no-proxy-server',
            '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1'])
        ctx = chromium.new_context(viewport={'width':360,'height':800},locale='ru-RU',
                                  reduced_motion='reduce',accept_downloads=True,service_workers='block')
        def only_local(route):
            if urlsplit(route.request.url).netloc!=origin:
                off_origin.append(route.request.url); route.abort()
            else:
                route.continue_()
        ctx.route('**/*',only_local)
        page=ctx.new_page(); page.on('pageerror',lambda error: errors.append(str(error)))
        page.set_default_timeout(6000)
        with page.expect_response(lambda r:r.url.endswith('/api/state')):
            page.goto('http://'+origin+'/')
        q=page.locator
        expect(q('#project-name')).to_be_enabled()
        q('#project-name').fill(DEMO['title']); q('#project-currency').select_option('RUB')

        def enough(list_selector, button_selector, count):
            parts=q(f'{list_selector} .line-editor')
            for i in range(parts.count(),count):
                q(button_selector).click(); expect(parts).to_have_count(i+1)
            expect(parts).to_have_count(count)
            return parts

        def fill(row, sample):
            row.locator('.line-label').fill(sample['title'])
            row.locator('.line-unit').select_option(sample['unit'])
            row.locator('.line-quantity').fill(sample['quantity'])
            row.locator('.line-rate').fill(sample['rate'])

        base=enough('#baseline-items','#baseline-add',3)
        for i,sample in enumerate(DEMO['baseline']): fill(base.nth(i),sample)
        with page.expect_response(lambda r:r.url.endswith('/api/baseline') and r.request.method=='PUT') as saved:
            q('#baseline-save').click()
        assert saved.value.status==200
        draft=state(port); assert D(draft['summary']['baseline'])==D(DEMO['expected']['baseline'])
        snapshot=workspace.read_bytes()
        q('#baseline-freeze').click(); expect(q('#confirm-dialog')).to_be_visible()
        q('#confirm-cancel').click(); expect(q('#confirm-dialog')).to_be_hidden()
        assert state(port)==draft and workspace.read_bytes()==snapshot
        q('#baseline-freeze').click(); expect(q('#confirm-dialog')).to_be_visible()
        with page.expect_response(lambda r:r.url.endswith('/api/freeze')) as frozen:
            q('#confirm-apply').click()
        assert frozen.value.status==200
        expect(q('#confirm-dialog')).to_be_hidden(); expect(q('#baseline-save')).to_be_disabled()
        first=state(port); assert first['baseline']['frozen']
        original={row['label']:row['id'] for row in first['baseline']['items']}

        def add_proposal(sample):
            q('#change-open').click(); expect(q('#change-dialog')).to_be_visible()
            q('#change-title').fill(sample['title']); q('#change-reason').fill(sample['reason'])
            remove=sample.get('removeTitle')
            rows=enough('#change-items','#change-add',len(sample['add'])+bool(remove))
            if remove:
                row=rows.first; row.locator('.line-direction').select_option('remove')
                row.locator('.line-source').select_option(original[remove])
                row.locator('.line-quantity').fill('1')
            for offset,entry in enumerate(sample['add'],start=int(bool(remove))):
                row=rows.nth(offset); row.locator('.line-direction').select_option('add'); fill(row,entry)
            with page.expect_response(lambda r:r.url.endswith('/api/changes')) as response: q('#change-save').click()
            assert response.value.status==200
            expect(q('#change-dialog')).to_be_hidden()
            return next(row['id'] for row in state(port)['changes'] if row['title']==sample['title'])

        ids=[add_proposal(s) for s in DEMO['changes']]
        for action,key in [('approve',ids[0]),('reject',ids[2])]:
            q(f'.change-{action}[data-change-id="{key}"]').click()
            expect(q('#confirm-dialog')).to_be_visible()
            with page.expect_response(lambda r:r.url.endswith('/api/decision')) as changed: q('#confirm-apply').click()
            assert changed.value.status==200
            expect(q('#confirm-dialog')).to_be_hidden()
        out=state(port)
        assert [x['status'] for x in out['changes']]==['approved','proposed','rejected']
        for field in ('baseline','current','pending','rejected'):
            sample_field='proposed' if field=='pending' else field
            assert as_money(q('#total-'+field).inner_text())==D(DEMO['expected'][sample_field]),field
        assert as_money(q('#total-approved').inner_text())==D('1750.45')
        expect(q('#timeline-list li')).to_have_count(7)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        assert not off_origin and not errors,(off_origin,errors)

        cached=workspace.read_bytes()
        if not q("#export-md").is_visible():
            q("#files-summary").click()
        with page.expect_download() as downloaded: q('#export-md').click()
        markdown=downloaded.value.path().read_text(encoding='utf-8')
        for sample in DEMO['changes']: assert sample['title'] in markdown
        with page.expect_download() as downloaded: q('#download-backup').click()
        saved=downloaded.value.path().read_bytes(); assert json.loads(saved)==json.loads(cached)
        assert workspace.read_bytes()==cached and state(port)==out
        if screenshots:
            screenshots.mkdir(parents=True,exist_ok=True)
            page.evaluate('window.scrollTo(0,0)')
            page.screenshot(path=str(screenshots/'cafe-summary-360.png'),full_page=True,animations='disabled')
        chromium.close()
    print('PASS Chromium 360 px: editable baseline, explicit cancel/freeze, replacement with existing baseline reference, separate approved/pending/rejected, timeline, verified local downloads')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--chromium'); parser.add_argument('--screens',type=Path)
    opts=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-browser-') as name:
        folder=Path(name)/'Сценарий кафе'; folder.mkdir()
        walk(folder,opts.chromium,opts.screens)
