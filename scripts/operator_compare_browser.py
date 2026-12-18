import argparse
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from operator_compare_check import seed
from operator_negotiation_check import state
from operator_support import DEMO,launched


def run(folder, executable):
    from playwright.sync_api import expect,sync_playwright
    db=folder/'Сверка истории.json'
    with launched(db) as p,sync_playwright() as pw:
        frozen,first,_,last,ids=seed(p); old=db.read_bytes(); origin=f'127.0.0.1:{p}'; errors=[]; foreign=[]; checks=[]
        bw=pw.chromium.launch(executable_path=executable,headless=True,args=['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1'])
        ctx=bw.new_context(viewport={'width':360,'height':800},locale='ru-RU',service_workers='block')
        def restriction(route):
            target=urlsplit(route.request.url)
            if target.netloc!=origin: foreign.append(route.request.url); route.abort()
            else:
                if target.path=='/api/history/compare': checks.append(route.request.post_data_json)
                route.continue_()
        ctx.route('**/*',restriction); page=ctx.new_page(); page.on('pageerror',lambda e: errors.append(str(e))); page.set_default_timeout(6500)
        with page.expect_response(lambda r:r.url.endswith('/api/state')): page.goto('http://'+origin+'/')
        q=page.locator; q('#timeline-summary').click(); source=q('#compare-from'); target=q('#compare-to'); submit=q('#compare-submit'); result=q('#compare-result')
        expect(source).to_be_visible(); permitted={str(x['revision']) for x in (frozen,first,last)}
        for selector in (source,target): assert {v for v in selector.locator('option').evaluate_all('(opts)=>opts.map(o=>o.value)') if v.isdigit()}==permitted
        a,b=first['revision'],last['revision']; source.select_option(str(a)); target.select_option(str(b)); expect(result).to_be_hidden()
        assert db.read_bytes()==old and not checks
        with page.expect_response(lambda r:r.url.endswith('/api/history/compare')) as compared: submit.click()
        body=compared.value.json(); assert body['comparison']['delta']=='3375.00' and checks[-1]=={'revision':b,'fromRevision':a,'toRevision':b}
        expect(result).to_be_visible(); expect(result.locator('.compare-entry')).to_have_count(1)
        expect(result.locator('.compare-entry')).to_contain_text(DEMO['changes'][1]['title']); expect(result).not_to_contain_text(DEMO['changes'][2]['title'])
        target.select_option(str(a)); expect(result).to_be_hidden()
        with page.expect_response(lambda r:r.url.endswith('/api/history/compare')) as identical: submit.click()
        assert identical.value.json()['comparison']['delta']=='0.00'; expect(result).to_be_visible(); expect(result.locator('.compare-entry')).to_have_count(0)
        assert db.read_bytes()==old and state(p)==last and len(checks)==2 and not errors and not foreign,(errors,foreign)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        bw.close()
    print('PASS Chromium 360: approved-only milestones, exact increase and empty same-revision comparison; filters invalidate result; no writes or outside calls')


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--chromium'); args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-compare-ui-') as name:
        folder=Path(name)/'Проверка истории'; folder.mkdir(); run(folder,args.chromium)
