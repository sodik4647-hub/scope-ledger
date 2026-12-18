from decimal import Decimal as D
from pathlib import Path
import tempfile
from operator_negotiation_check import line, modify, proposal, state
from operator_support import DEMO, http, launched


def preview(p, before, key, *, status=200):
    return http(p,'POST','/api/decision/preview',{'revision':before['revision'],'id':key},status=status)


def approve(p, before, key):
    return modify(p,before,'POST','/api/decision',id=key,status='approved')


def normal(folder):
    db=folder/'Предпросмотр кафе.json'
    with launched(db) as p:
        draft=modify(p,state(p),'PUT','/api/baseline',name=DEMO['title'],currency='RUB',items=[line(x) for x in DEMO['baseline']])
        frozen=modify(p,draft,'POST','/api/freeze'); form=proposal(DEMO['changes'][0],frozen['baseline']['items'])
        saved=modify(p,frozen,'POST','/api/changes',**form); first=saved['changes'][-1]; key=first['id']; raw=db.read_bytes()
        plan=preview(p,saved,key); v=plan['preview']
        assert plan['revision']==saved['revision'] and v['id']==key
        assert (v['currentTotal'],v['changeAmount'],v['nextTotal'])==('29750.00','1750.45','31500.45')
        assert [v['items'][line['id']] for line in first['items']]==['-5000.00','6750.45']
        assert state(p)==saved and db.read_bytes()==raw
        second=modify(p,saved,'POST','/api/changes',**(form|{'title':'Другая версия задачи на тот же слот'})); other=second['changes'][-1]['id']; raw=db.read_bytes()
        assert preview(p,saved,key,status=409)['error']=='stale'
        assert http(p,'POST','/api/decision',{'revision':saved['revision'],'id':key,'status':'approved'},status=409)['error']=='stale'
        assert state(p)==second and db.read_bytes()==raw
        refreshed=preview(p,second,key)['preview']; assert refreshed==v
        actual=approve(p,second,key); assert actual['summary']['total']==refreshed['nextTotal'] and actual['summary']['byChange'][key]==refreshed['changeAmount']
        assert actual['summary']['removable']==refreshed['removable']
        raw=db.read_bytes(); assert preview(p,actual,other,status=409)['error']=='overdraw'
        preview(p,actual,key,status=409)
        assert state(p)==actual and db.read_bytes()==raw
        no=modify(p,actual,'POST','/api/decision',id=other,status='rejected'); assert no['summary']['total']==actual['summary']['total']
    print('PASS preview café replacement: precise before/delta/after; stale preview and decision rejected; competing removal no write; approval equals preview; rejection leaves total')


def small(folder):
    db=folder/'Округление предпросмотра.json'
    with launched(db) as p:
        active=modify(p,state(p),'PUT','/api/baseline',name='Условная смета',currency='RUB',items=[{'label':'Условное время','unit':'hour','quantity':'0.03','rate':'0.50'}]); active=modify(p,active,'POST','/api/freeze')
        base=active['baseline']['items'][0]['id']; entries=[]
        for suffix in ('первая','вторая','третья'):
            active=modify(p,active,'POST','/api/changes',title=f'Часть: {suffix}',reason='Только учебное округление.',items=[{'direction':'remove','baselineId':base,'quantity':'0.01'}]); entries.append(active['changes'][-1])
        for change, expected in zip(entries,[('0.02','-0.01','0.01','0.02'),('0.01','0.00','0.01','0.01'),('0.01','-0.01','0.00','0.00')]):
            key=change['id']; raw=db.read_bytes(); v=preview(p,active,key)['preview']
            assert active['summary']['byChange'][key]=='-0.01' and (v['currentTotal'],v['changeAmount'],v['nextTotal'],v['removable'][base])==expected
            assert v['items'][change['items'][0]['id']]==expected[1]
            assert db.read_bytes()==raw and state(p)==active
            active=approve(p,active,key)
            assert active['summary']['total']==expected[2] and active['summary']['byChange'][key]==expected[1]
        assert D(active['summary']['approved'])==D('-0.02')
    print('PASS fractional hours preview: second standalone -0.01 estimate becomes exact 0.00; three approvals conserve original cents')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-preview-') as name:
        folder=Path(name)/'Проверка расчёта'; folder.mkdir(); normal(folder); small(folder)
