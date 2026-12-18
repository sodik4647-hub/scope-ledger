import argparse
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from operator_current_scope_check import seed
from operator_negotiation_check import modify,state
from operator_support import DEMO,launched


def run(folder, executable):
    from playwright.sync_api import expect,sync_playwright
    db=folder/'Текущая работа и выгрузка.json'
    with launched(db) as p,sync_playwright() as pw:
        _,_,current,secret=seed(p); raw=db.read_bytes(); origin=f'127.0.0.1:{p}'; errors=[]; foreign=[]; downloads=[]
        bw=pw.chromium.launch(executable_path=executable,headless=True,args=['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1'])
        ctx=bw.new_context(viewport={'width':360,'height':800},locale='ru-RU',service_workers='block',accept_downloads=True)
        def guard(route):
            target=urlsplit(route.request.url)
            if target.netloc!=origin: foreign.append(route.request.url); route.abort()
            else: route.continue_()
        ctx.route('**/*',guard); page=ctx.new_page(); page.on('pageerror',lambda e: errors.append(str(e))); page.on('download',lambda dl:downloads.append(dl.suggested_filename)); page.set_default_timeout(6500)
        with page.expect_response(lambda r:r.url.endswith('/api/state')): page.goto('http://'+origin+'/')
        q=page.locator; q('#current-scope-panel > summary').click(); preview=q('#current-scope-preview'); download=q('#current-scope-download'); result=q('#current-scope-result')
        expect(download).to_be_disabled(); expect(result).to_be_hidden()
        with page.expect_response(lambda r:r.url.endswith('/api/scope/current')) as shown: preview.click()
        assert shown.value.json()['composition']['total']=='29625.45'
        expect(result).to_be_visible(); expect(result.locator('.current-scope-row')).to_have_count(4)
        expect(result).to_contain_text('Передача исходников'); expect(result).to_contain_text('Гостевое меню с категориями')
        for name in ('Первичная сборка меню',DEMO['changes'][1]['title'],DEMO['changes'][2]['title'],secret): expect(result).not_to_contain_text(name)
        assert db.read_bytes()==raw and state(p)==current and not downloads
        with page.expect_download() as downloaded: download.click()
        assert downloaded.value.suggested_filename=='scope-ledger-current-scope.md'; exported=downloaded.value.path().read_text(encoding='utf-8')
        assert '29625.45' in exported and secret not in exported and DEMO['changes'][1]['title'] not in exported
        assert db.read_bytes()==raw and state(p)==current
        assert downloads==['scope-ledger-current-scope.md']
        next_proposed=modify(p,current,'POST','/api/changes',title='Дополнительная сдача',reason='Фиктивная новая согласованная работа.',items=[{'direction':'add','label':'Контроль передачи страницы','unit':'fixed','quantity':'1','rate':'50'}])
        next_state=modify(p,next_proposed,'POST','/api/decision',id=next_proposed['changes'][-1]['id'],status='approved'); next_raw=db.read_bytes()
        with page.expect_response(lambda r:r.url.endswith('/api/scope/current')) as stale: download.click()
        assert stale.value.status==409 and stale.value.json()['error']=='stale'
        expect(result).to_be_hidden(); expect(download).to_be_disabled(); assert downloads==['scope-ledger-current-scope.md']
        with page.expect_response(lambda r:r.url.endswith('/api/scope/current')) as updated: preview.click()
        assert updated.value.json()['composition']['total']=='29675.45'; expect(result).to_contain_text('Контроль передачи страницы')
        expect(result.locator('.current-scope-row')).to_have_count(5)
        assert db.read_bytes()==next_raw and state(p)==next_state and not errors and not foreign,(errors,foreign)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        bw.close()
    print('PASS Chromium 360: agreed-only scopes preview/download; no private rows; stale download produces no file; local refresh reconciles new work and total')


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--chromium'); a=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-current-ui-') as name:
        folder=Path(name)/'Проверка согласованного состава'; folder.mkdir(); run(folder,a.chromium)
