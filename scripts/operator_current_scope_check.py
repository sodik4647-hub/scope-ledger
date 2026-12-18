from decimal import Decimal as D
from pathlib import Path
import tempfile
from operator_negotiation_check import line,modify,proposal,state
from operator_support import DEMO,http,launched


def seed(p):
    start=modify(p,state(p),'PUT','/api/baseline',name=DEMO['title'],currency='RUB',items=[line(x) for x in DEMO['baseline']]); frozen=modify(p,start,'POST','/api/freeze'); v=frozen; ids=[]
    for c in DEMO['changes']:
        v=modify(p,v,'POST','/api/changes',**proposal(c,frozen['baseline']['items'])); ids.append(v['changes'][-1]['id'])
    first=modify(p,v,'POST','/api/decision',id=ids[0],status='approved')
    rejected=modify(p,first,'POST','/api/decision',id=ids[2],status='rejected')
    hours=frozen['baseline']['items'][1]['id']
    reason='Закрытая заметка проверки: сократили черновые работы, это не клиентский текст.'
    proposed=modify(p,rejected,'POST','/api/changes',title='Сократить вёрстку и передать файлы',reason=reason,items=[
        {'direction':'remove','baselineId':hours,'quantity':'1.25'},
        {'direction':'add','label':'Передача исходников','unit':'fixed','quantity':'1','rate':'0'}])
    latest=modify(p,proposed,'POST','/api/decision',id=proposed['changes'][-1]['id'],status='approved')
    return start,frozen,latest,reason


def composition(p, rev, kind='json',status=200,raw=False):
    return http(p,'POST','/api/scope/current',{'revision':rev,'format':kind},status=status,raw=raw)


def run(folder):
    db=folder/'Текущий состав кафе.json'
    with launched(db) as p:
        empty=state(p)
        assert composition(p,empty['revision'],status=409)['error']=='not-frozen' and not db.exists()
        _,frozen,latest,reason=seed(p); rev=latest['revision']; stored=db.read_bytes(); answer=composition(p,rev); c=answer['composition']
        assert answer['revision']==rev and (c['currency'],c['total'],c['baselineCount'],c['additionCount'])==('RUB','29625.45',2,2)
        assert http(p,'POST','/api/scope/current',{'revision':rev})==answer
        items={r['label']:r for r in c['items']}
        assert set(items)=={'Дизайн первого экрана','Верстка и мобильная адаптация','Гостевое меню с категориями','Передача исходников'}
        remaining=items['Верстка и мобильная адаптация']; extra=items['Передача исходников']; original=frozen['baseline']['items'][1]
        assert [remaining[k] for k in ('id','source','unit','quantity','rate','amount')]==[original['id'],'baseline','hour','7.25','1500.00','10875.00']
        assert [extra[k] for k in ('source','unit','quantity','amount','changeId')]==['approved-addition','fixed','1.00','0.00',latest['changes'][-1]['id']]
        assert sum(D(row['amount']) for row in items.values())==D(c['total'])==D(latest['summary']['total'])
        hdr,data=composition(p,rev,'markdown',raw=True); md=data.decode('utf-8'); assert 'scope-ledger-current-scope.md' in hdr.get('Content-Disposition','')
        assert all(label in md for label in items) and '29625.45' in md
        forbidden=['Первичная сборка меню',DEMO['changes'][1]['title'],DEMO['changes'][2]['title'],*(c['reason'] for c in DEMO['changes']),reason]
        assert not any(token in md for token in forbidden)
        _,private=http(p,'GET','/api/export.md',raw=True); full=private.decode('utf-8'); assert all(token in full for token in forbidden)
        assert composition(p,rev-1,'markdown',status=409)['error']=='stale'
        composition(p,rev,'csv',status=400)
        assert db.read_bytes()==stored and state(p)==latest
    print('PASS agreed scope: baseline residual 7.25 h and two approved adds including a 0.00 handoff; agrees with total 29625.45; export excludes internal/rejected/pending/removed entries, no writes')
    with launched(folder/'Полное снятие.json') as p:
        v=modify(p,state(p),'PUT','/api/baseline',name='Условная смета',currency='RUB',items=[{'label':'Условное время','unit':'hour','quantity':'0.03','rate':'0.50'}]); v=modify(p,v,'POST','/api/freeze'); ident=v['baseline']['items'][0]['id']
        for i, qty in enumerate(('0.01','0.02'),1):
            v=modify(p,v,'POST','/api/changes',title=f'Убрать часть {i}',reason='Учебная проверка округления.',items=[{'direction':'remove','baselineId':ident,'quantity':qty}]); v=modify(p,v,'POST','/api/decision',id=v['changes'][-1]['id'],status='approved')
            c=composition(p,v['revision'])['composition']; assert D(c['total'])==D(v['summary']['total'])
            if i==1: assert (c['items'][0]['quantity'],c['items'][0]['amount'])==('0.02','0.01')
            else: assert c['total']=='0.00' and not c['items'] and c['baselineCount']==c['additionCount']==0
    print('PASS frozen scope with rounding and empty fully-removed result; an unfrozen draft is not represented as agreed')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-current-') as name:
        folder=Path(name)/'Согласованный состав'; folder.mkdir(); run(folder)
