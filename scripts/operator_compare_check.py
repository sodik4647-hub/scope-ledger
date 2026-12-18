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
    last=modify(p,rejected,'POST','/api/decision',id=ids[1],status='approved')
    return frozen,first,rejected,last,ids


def compare(p,r,a,b,status=200):
    return http(p,'POST','/api/history/compare',{'revision':r,'fromRevision':a,'toRevision':b},status=status)


def run(folder):
    db=folder/'Переговоры и ревизии.json'
    with launched(db) as p:
        frozen,first,rejected,last,ids=seed(p); fr,a,x,b=[row['revision'] for row in (frozen,first,rejected,last)]; raw=db.read_bytes()
        full=compare(p,b,fr,b); assert full['revision']==b; d=full['comparison']
        assert (d['currency'],d['baseline'],d['from']['total'],d['to']['total'],d['delta'])==('RUB','29750.00','29750.00','34875.45','5125.45')
        assert (d['from']['revision'],d['to']['revision'],d['from']['approvedCount'],d['to']['approvedCount'])==(fr,b,0,2)
        assert [(item['id'],item['decidedRevision'],item['amount']) for item in d['added']]==[(ids[0],a,'1750.45'),(ids[1],b,'3375.00')]
        one=compare(p,b,a,b)['comparison']; assert (one['from']['total'],one['to']['total'],one['delta'])==('31500.45','34875.45','3375.00')
        assert [item['title'] for item in one['added']]==[DEMO['changes'][1]['title']]
        same=compare(p,b,a,a)['comparison']; assert same['delta']=='0.00' and not same['added'] and same['from']==same['to']
        compare(p,b,b,fr,400); compare(p,b,str(fr),b,400)
        assert compare(p,b,fr,x,409)['error']=='history-unavailable'
        assert compare(p,b,1,b,409)['error']=='history-unavailable'
        assert compare(p,x,fr,b,409)['error']=='stale'
        assert db.read_bytes()==raw and state(p)==last
    print('PASS: settled-only compare is read-only; baseline→two decisions, one-step delta and same-revision zero; rejected/draft/invalid/stale refused')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='scope-ledger-ops-compare-') as name:
        folder=Path(name)/'Согласованные ревизии'; folder.mkdir(); run(folder)
