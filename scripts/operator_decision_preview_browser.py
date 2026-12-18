import argparse
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from operator_negotiation_browser import as_money
from operator_negotiation_check import line,modify,proposal,state
from operator_support import DEMO,launched


def run(folder, executable):
    from playwright.sync_api import expect,sync_playwright
    db=folder/'Расчёт изменения.json'
    with launched(db) as p,sync_playwright() as pw:
        raw=modify(p,state(p),'PUT','/api/baseline',name=DEMO['title'],currency='RUB',items=[line(x) for x in DEMO['baseline']]); frozen=modify(p,raw,'POST','/api/freeze'); form=proposal(DEMO['changes'][0],frozen['baseline']['items'])
        saved=modify(p,frozen,'POST','/api/changes',**form); key=saved['changes'][-1]['id']; old=db.read_bytes()
        origin=f'127.0.0.1:{p}'; errors=[]; foreign=[]; sent=[]; held=[]; paused=True
        bw=pw.chromium.launch(executable_path=executable,headless=True,args=['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1'])
        ctx=bw.new_context(viewport={'width':360,'height':800},locale='ru-RU',service_workers='block')
        def restriction(route):
            target=urlsplit(route.request.url)
            if target.netloc!=origin: foreign.append(route.request.url); route.abort()
            else:
                sent.append((route.request.method,target.path))
                if paused and target.path=='/api/decision/preview':
                    held.append(route)
                else:
                    route.continue_()
        ctx.route('**/*',restriction); page=ctx.new_page(); page.on('pageerror',lambda e: errors.append(str(e))); page.set_default_timeout(6500)
        page.goto('http://'+origin+'/'); q=page.locator
        approval=lambda ident:q(f'.change-approve[data-change-id="{ident}"]')
        confirm=q('#confirm-apply'); detail=q('#confirm-preview')
        with page.expect_request(lambda req:req.url.endswith('/api/decision/preview')):
            approval(key).click()
        expect(q('#confirm-dialog')).to_be_visible(); expect(confirm).to_be_disabled(); expect(detail).to_be_hidden()
        assert len(held)==1 and db.read_bytes()==old and state(p)==saved
        paused=False; held.pop().continue_()
        expect(detail).to_be_visible(); expect(confirm).to_be_enabled()
        assert [as_money(value) for value in detail.locator('.decision-preview-totals dd').all_text_contents()]==[29750,as_money('1750,45'),as_money('31500,45')]
        expect(detail.locator('.decision-preview-lines')).to_contain_text('Первичная сборка меню'); expect(detail.locator('.decision-preview-residual')).to_contain_text('0.00')
        q('#confirm-cancel').click(); expect(q('#confirm-dialog')).to_be_hidden(); assert db.read_bytes()==old and not any(path=='/api/decision' for _,path in sent)
        approval(key).click(); expect(detail).to_be_visible(); expect(confirm).to_be_enabled()
        competing=modify(p,saved,'POST','/api/changes',**(form|{'title':'Вторая формулировка той же замены'})); other=competing['changes'][-1]['id']; unchanged=db.read_bytes()
        with page.expect_response(lambda r:r.url.endswith('/api/decision')) as stale: confirm.click()
        assert stale.value.status==409; expect(confirm).to_be_disabled(); expect(q('#confirm-refresh')).to_be_visible(); assert db.read_bytes()==unchanged and state(p)==competing
        q('#confirm-refresh').click(); expect(detail).to_be_visible(); expect(confirm).to_be_enabled()
        with page.expect_response(lambda r:r.url.endswith('/api/decision')) as accepted: confirm.click()
        assert accepted.value.status==200
        expect(q('#confirm-dialog')).to_be_hidden(); accepted_state=state(p); assert accepted_state['summary']['total']=='31500.45'
        still=db.read_bytes()
        with page.expect_response(lambda r:r.url.endswith('/api/decision/preview')) as too_much: approval(other).click()
        assert too_much.value.status==409 and too_much.value.json()['error']=='overdraw'
        expect(confirm).to_be_disabled(); expect(detail).to_be_hidden(); q('#confirm-cancel').click()
        assert db.read_bytes()==still and state(p)==accepted_state and not errors and not foreign,(errors,foreign)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        bw.close()
    print('PASS Chromium: read-only amounts/remaining, confirm waits for actual server, cancel no write, stale requires fresh preview, excessive removal refused')


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--chromium'); args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-preview-ui-') as name:
        folder=Path(name)/'Проверка расчёта'; folder.mkdir(); run(folder,args.chromium)
