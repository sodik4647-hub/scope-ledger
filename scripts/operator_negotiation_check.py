"""Run the café negotiation through the same HTTP paths as the local UI."""

from decimal import Decimal as D
from pathlib import Path
import json
import subprocess
import sys
import tempfile

from operator_support import DEMO, ROOT, http, launched


def state(port):
    return http(port, 'GET', '/api/state')


def modify(port, before, method, route, **fields):
    return http(port, method, route, {'revision': before['revision'], **fields})


def line(row):
    return {'label': row['title'], **{key: row[key] for key in ('unit', 'quantity', 'rate')}}


def proposal(sample, baseline):
    items = []
    if sample.get('removeTitle'):
        ref = next(row for row in baseline if row['label'] == sample['removeTitle'])
        items.append({'direction': 'remove', 'baselineId': ref['id'], 'quantity': '1'})
    items.extend({'direction': 'add', **line(row)} for row in sample['add'])
    return {'title': sample['title'], 'reason': sample['reason'], 'items': items}


def summary(value, *, pending=None, rejected=None):
    totals = value['summary']
    expected = DEMO['expected']
    assert D(totals['baseline']) == D(expected['baseline'])
    assert D(totals['approved']) == D(DEMO['changes'][0]['expectedDelta'])
    assert D(totals['total']) == D(expected['current'])
    if pending is not None:
        assert D(totals['pending']) == D(pending)
    if rejected is not None:
        assert D(totals['rejected']) == D(rejected)


def cli(*args, expected=0, cwd):
    p = subprocess.run([sys.executable, '-B', str(ROOT/'server.py'), *map(str,args)], cwd=cwd,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    assert (p.returncode == 0) == (expected == 0), (args,p.returncode,p.stdout,p.stderr)
    return p.stdout


def walk(folder):
    db = folder/'Смета кафе.json'
    with launched(db) as port:
        empty = state(port)
        details = {'name': DEMO['title'], 'currency': 'RUB', 'items': [line(x) for x in DEMO['baseline']]}
        draft = modify(port,empty,'PUT','/api/baseline',**details)
        assert draft['revision'] == empty['revision'] + 1 and not draft['baseline']['frozen']
        assert D(draft['summary']['baseline']) == D(DEMO['expected']['baseline'])
        base = draft['baseline']['items']
        assert len(base) == len(DEMO['baseline']) and len({item['id'] for item in base}) == len(base)
        first = proposal(DEMO['changes'][0],base)
        before_freeze = db.read_bytes()
        http(port,'POST','/api/changes',{'revision':draft['revision'],**first},status=409)
        assert db.read_bytes() == before_freeze and state(port) == draft
        frozen = modify(port,draft,'POST','/api/freeze')
        assert frozen['baseline']['frozen'] and frozen['baseline']['items'] == base
        saved = db.read_bytes()
        http(port,'PUT','/api/baseline',{'revision':frozen['revision'],**details},status=409)
        assert db.read_bytes() == saved and state(port) == frozen

        active = frozen
        ids = []
        for sample in DEMO['changes']:
            request = proposal(sample,base)
            before = active
            active = modify(port,active,'POST','/api/changes',**request)
            assert active['revision'] == before['revision'] + 1
            new = next(row for row in active['changes'] if row['title']==sample['title'])
            assert new['status'] == 'proposed'
            ids.append(new['id'])
            saved = db.read_bytes()
            http(port,'POST','/api/changes',{'revision':before['revision'],**request},status=409)
            assert state(port) == active and db.read_bytes() == saved

        accepted = modify(port,active,'POST','/api/decision',id=ids[0],status='approved')
        rejected = modify(port,accepted,'POST','/api/decision',id=ids[2],status='rejected')
        summary(rejected,pending=DEMO['expected']['proposed'],rejected=DEMO['expected']['rejected'])
        assert rejected['baseline'] == frozen['baseline']
        assert {r['id']:r['status'] for r in rejected['changes']} == dict(zip(ids,('approved','proposed','rejected')))
        assert [e['action'] for e in rejected['events']] == [
            'baseline-updated','baseline-frozen','change-proposed','change-proposed','change-proposed','change-approved','change-rejected'
        ]
        assert [e.get('changeId') for e in rejected['events'][2:]] == [*ids,ids[0],ids[2]]
        assert [e['revision'] for e in rejected['events']] == list(range(1,8))
        snapshot = db.read_bytes()
        http(port,'POST','/api/decision',{'revision':rejected['revision'],'id':ids[0],'status':'rejected'},status=409)
        assert state(port) == rejected and db.read_bytes() == snapshot

        hdr, md = http(port,'GET','/api/export.md',raw=True)
        text = md.decode('utf-8')
        assert 'attachment' in hdr.get('Content-Disposition','').lower()
        for sample in DEMO['changes']:
            assert sample['title'] in text, sample['title']
        hdr, backup = http(port,'GET','/api/backup',raw=True)
        assert 'attachment' in hdr.get('Content-Disposition','').lower()
        assert db.read_bytes() == snapshot and state(port) == rejected
        backup_path = folder/'Резервная копия.json'
        backup_path.write_bytes(backup)
        copied = folder/'Восстановленная смета.json'
        before_paths = set(folder.iterdir())
        metadata = json.loads(cli('inspect-backup',backup_path,cwd=folder))
        assert {k:metadata[k] for k in ('revision','frozen','baselineCount','changesCount','eventsCount')} == {
            'revision':rejected['revision'],'frozen':True,'baselineCount':3,'changesCount':3,'eventsCount':7
        }
        assert DEMO['title'] not in json.dumps(metadata,ensure_ascii=False)
        assert set(folder.iterdir())==before_paths and not copied.exists()
        cli('restore-backup',backup_path,'--db',copied,cwd=folder)
        original_copy = copied.read_bytes()
        cli('restore-backup',backup_path,'--db',copied,expected=1,cwd=folder)
        assert copied.read_bytes()==original_copy and db.read_bytes()==snapshot
        assert json.loads(backup)==json.loads(original_copy)
        with launched(copied) as pcopy:
            assert state(pcopy)==rejected
            future=modify(pcopy,rejected,'POST','/api/decision',id=ids[1],status='approved')
            assert D(future['summary']['total']) == D(DEMO['expected']['current']) + D(DEMO['expected']['proposed'])
        assert state(port)==rejected and db.read_bytes()==snapshot
    with launched(db) as restarted:
        assert state(restarted)==rejected
    print('PASS: café baseline/freeze, replacement, distinct three outcomes, stale-write refusal, Markdown and exact JSON recovery into isolated workspace; no client operations')


def small_rounding_branch(folder):
    """Four ordinary competing removal requests for one deliberately tiny artificial quantity."""
    db=folder/'Дробные часы.json'
    with launched(db) as port:
        active=modify(port,state(port),'PUT','/api/baseline',name='Проверка дробных часов',currency='RUB',
                      items=[{'label':'Условное время','unit':'hour','quantity':'0,03','rate':'0.50'}])
        active=modify(port,active,'POST','/api/freeze')
        b=active['baseline']['items'][0]['id']; ids=[]
        for title,qty in (('Первая часть','0.01'),('Вторая часть','0.01'),('Третья часть','0.01'),('Лишняя заявка','0.02')):
            active=modify(port,active,'POST','/api/changes',title=title,reason='Условный пример округления.',
                          items=[{'direction':'remove','baselineId':b,'quantity':qty}]); ids.append(active['changes'][-1]['id'])
        assert D(active['summary']['baseline'])==D('0.02')
        for i,ident in enumerate(ids[:3]):
            active=modify(port,active,'POST','/api/decision',id=ident,status='approved')
            assert D(active['summary']['total'])==[D('0.01'),D('0.01'),D('0.00')][i]
        assert D(active['summary']['approved'])==D('-0.02')
        raw=db.read_bytes()
        http(port,'POST','/api/decision',{'revision':active['revision'],'id':ids[3],'status':'approved'},status=409)
        assert db.read_bytes()==raw and state(port)==active
    print('PASS: three fractional removal approvals conserve both original cents, competing overshoot stays proposed and does not write')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-') as name:
        folder=Path(name)/'Проверка сметы'; folder.mkdir()
        walk(folder)
        small_rounding_branch(folder)
