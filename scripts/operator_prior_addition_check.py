import json
from pathlib import Path
import tempfile
from operator_negotiation_check import cli,modify,state
from operator_support import ROOT,http,launched

OLD=ROOT/'examples'/'cafe-website-demo-backup.json'
OLD_MENU='Гостевое меню с категориями'
NEW_MENU='Короткое меню с QR'
REQUEST='Заменить согласованное гостевое меню'
SECRET='Внутренняя запись для проверки: упрощаем первый экран.'


def restore_old(folder):
    db=folder/'Совместимая смета кафе.json'; old=OLD.read_bytes()
    metadata=json.loads(cli('inspect-backup',OLD,cwd=folder))
    assert metadata['schema']==1 and metadata['summary']['total']=='31500.45'
    cli('restore-backup',OLD,'--db',db,cwd=folder)
    assert db.read_bytes()==old and OLD.read_bytes()==old
    return db,old


def saved_menu(v):
    prior=next(c for c in v['changes'] if c['status']=='approved' and c['title']==OLD_MENU)
    source=next(r for r in prior['items'] if r['direction']=='add' and r['label']==OLD_MENU)
    return prior,source


def request(source):
    return {'title':REQUEST,'reason':SECRET,'items':[{'direction':'remove','addedItemId':source['id'],'quantity':'1'},
        {'direction':'add','label':NEW_MENU,'unit':'item','quantity':'1','rate':'4200.10'}]}


def preview(p,v,ident,status=200):
    return http(p,'POST','/api/decision/preview',{'revision':v['revision'],'id':ident},status=status)


def approve(p,v,ident): return modify(p,v,'POST','/api/decision',id=ident,status='approved')


def current(p,v): return http(p,'POST','/api/scope/current',{'revision':v['revision']})['composition']


def walk(folder):
    db,old=restore_old(folder)
    with launched(db) as p:
        start=state(p); assert start['schema']==1 and start['summary']['total']=='31500.45' and db.read_bytes()==old
        prior,source=saved_menu(start); payload=request(source); sid=source['id']
        assert start['summary']['removableAdditions'][sid]=='1.00'
        for forbidden in [c['items'][0]['id'] for c in start['changes'] if c['status']!='approved']:
            bad={'revision':start['revision'],'title':'Недоступная строка','reason':'Проверка старой копии.','items':[{'direction':'remove','addedItemId':forbidden,'quantity':'1'}]}
            http(p,'POST','/api/changes',bad,status=400)
        assert db.read_bytes()==old and state(p)==start
        pending=modify(p,start,'POST','/api/changes',**payload); first=pending['changes'][-1]; key=first['id']; raw=db.read_bytes()
        assert pending['schema']==2 and pending['summary']['total']=='31500.45' and pending['summary']['removableAdditions'][sid]=='1.00'
        assert pending['baseline']==start['baseline'] and pending['changes'][:len(start['changes'])]==start['changes']
        quote=preview(p,pending,key)['preview']; assert (quote['currentTotal'],quote['changeAmount'],quote['nextTotal'])==('31500.45','-2550.35','28950.10')
        assert quote['removableAdditions'][sid]=='0.00' and quote['items'][first['items'][0]['id']]=='-6750.45'
        assert db.read_bytes()==raw and state(p)==pending and OLD.read_bytes()==old
        competitor=modify(p,pending,'POST','/api/changes',**(payload|{'title':'Та же замена на согласовании'})); other=competitor['changes'][-1]['id']; raw=db.read_bytes()
        assert http(p,'POST','/api/decision',{'revision':pending['revision'],'id':key,'status':'approved'},status=409)['error']=='stale'
        assert db.read_bytes()==raw and state(p)==competitor
        refreshed=preview(p,competitor,key)['preview']; assert refreshed==quote
        done=approve(p,competitor,key); rev=done['revision']; assert done['summary']['total']=='28950.10' and done['summary']['removableAdditions'][sid]=='0.00'
        assert done['baseline']==start['baseline'] and done['changes'][0]==prior
        assert done['events'][:len(start['events'])]==start['events']
        raw=db.read_bytes(); assert preview(p,done,other,status=409)['error']=='overdraw'
        assert db.read_bytes()==raw and state(p)==done
        c=current(p,done); assert c['total']=='28950.10' and NEW_MENU in {r['label'] for r in c['items']} and OLD_MENU not in {r['label'] for r in c['items']}
        comparison=http(p,'POST','/api/history/compare',{'revision':rev,'fromRevision':prior['decidedRevision'],'toRevision':rev})['comparison']
        assert comparison['from']['total']=='31500.45' and comparison['to']['total']=='28950.10' and comparison['delta']=='-2550.35'
        _,full=http(p,'GET','/api/export.md',raw=True); _,narrow=http(p,'POST','/api/scope/current',{'revision':rev,'format':'markdown'},raw=True)
        assert OLD_MENU in full.decode() and SECRET in full.decode() and OLD_MENU not in narrow.decode() and SECRET not in narrow.decode()
        _,backup=http(p,'GET','/api/backup',raw=True); assert json.loads(backup)['schema']==2 and OLD.read_bytes()==old
        artifact=folder/'Копия после замены.json'; artifact.write_bytes(backup); restored=folder/'Подтверждённое восстановление.json'
        cli('restore-backup',artifact,'--db',restored,cwd=folder); assert restored.read_bytes()==backup
        with launched(restored) as copy: assert state(copy)==done and current(copy,done)==c
        assert db.read_bytes()==raw and state(p)==done and OLD.read_bytes()==old
    print('PASS old v1 archive exact→v2 proposal without quote change→explicit replacement 31500.45→28950.10; stale/overdraw; original approval/history unchanged, new backup restores')


def cents(folder):
    with launched(folder/'Частичный остаток добавления.json') as p:
        v=modify(p,state(p),'PUT','/api/baseline',name='Условная смета',currency='RUB',items=[{'label':'Условная бесплатная база','unit':'item','quantity':'1','rate':'0'}]); v=modify(p,v,'POST','/api/freeze'); v=modify(p,v,'POST','/api/changes',title='Добавить десятичные часы',reason='Только учебная арифметика.',items=[{'direction':'add','label':'Дополнительные часы','unit':'hour','quantity':'0.03','rate':'0.50'}]); v=approve(p,v,v['changes'][-1]['id']); addition=v['changes'][-1]['items'][0]['id']; original=v['changes'][-1]
        for i,(credit,rest,amount) in enumerate((('-0.01','0.02','0.01'),('0.00','0.01','0.01'),('-0.01','0.00','0.00')),1):
            v=modify(p,v,'POST','/api/changes',title=f'Часть добавления {i}',reason='Учебная проверка округления.',items=[{'direction':'remove','addedItemId':addition,'quantity':'0.01'}]); key=v['changes'][-1]['id']; q=preview(p,v,key)['preview']; assert (q['changeAmount'],q['removableAdditions'][addition],q['nextTotal'])==(credit,rest,amount)
            v=approve(p,v,key); assert v['summary']['total']==amount and v['changes'][0]==original
            r=next((x for x in current(p,v)['items'] if x['id']==addition),None)
            assert (r['quantity'],r['amount'])==(rest,amount) if r else rest=='0.00'
    print('PASS partial approved addition refunds exact cents -0.01, 0.00, -0.01; exhausted line omitted; old approval unchanged')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='scope-ledger-v6-ops-') as name:
        folder=Path(name)/'Проверка замены'; folder.mkdir(); walk(folder); cents(folder)
