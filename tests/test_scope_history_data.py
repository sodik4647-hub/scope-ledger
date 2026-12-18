"""Approved-only historical comparison checks, isolated from HTTP/UI owners."""

from copy import deepcopy
import unittest

from scope_qa_support import ScopeCase
from scope_history import compare_approved
from scope_math import ScopeError
from test_scope_export_data import change, negotiation, remove, row, snapshot


def event(revision, action, change_id=None):
    data = {'revision': revision, 'action': action, 'at': f'2026-12-17T08:03:{revision:02d}Z'}
    return data if change_id is None else {**data, 'changeId': change_id}


class HistoricalApprovalData(unittest.TestCase):
    def test_from_freeze_to_approved_reconstructs_totals_not_other_paper_amounts(self):
        data = negotiation()
        original = deepcopy(data)
        result = compare_approved(data, 2, 4)
        self.assertEqual(result['from'], {'revision':2,'at':data['events'][1]['at'],'approved':'0.00','total':'29750.00','approvedCount':0})
        self.assertEqual(result['to'], {'revision':4,'at':data['events'][3]['at'],'approved':'1750.45','total':'31500.45','approvedCount':1})
        self.assertEqual(result['baseline'],'29750.00')
        self.assertEqual(result['currency'],'RUB')
        self.assertEqual(result['delta'],'1750.45')
        approved = data['changes'][0]
        self.assertEqual(result['added'], [{'id':approved['id'],'title':approved['title'],'decidedRevision':4,'amount':'1750.45'}])
        self.assertEqual(data,original)
        self.assertNotIn('Необязательная интеграция',str(result))
        self.assertNotIn('Не в этой версии',str(result))

    def test_final_cent_in_historical_window_replays_earlier_approvals_not_only_window(self):
        base = row(1,'Встреча','hour','1.00','0.01')
        early_created = change(30,'approved',6,[remove(21,base,'0.50')],title='Позже одобрен')
        early_approved = change(31,'approved',5,[remove(22,base,'0.50')],title='Раньше одобрен')
        data = snapshot([base],[early_created,early_approved],revision=6,currency='USD',events=[
            event(1,'baseline-updated'),event(2,'baseline-frozen'),event(3,'change-proposed',early_created['id']),
            event(4,'change-proposed',early_approved['id']),event(5,'change-approved',early_approved['id']),
            event(6,'change-approved',early_created['id']),
        ])
        both = compare_approved(data,2,6)
        self.assertEqual([(i['title'],i['amount']) for i in both['added']],[('Раньше одобрен','0.00'),('Позже одобрен','-0.01')])
        last = compare_approved(data,5,6)
        self.assertEqual(last['delta'],'-0.01')
        self.assertEqual(last['from']['approvedCount'],1)
        self.assertEqual(last['from']['total'],'0.01')
        self.assertEqual(last['to']['total'],'0.00')
        self.assertEqual(last['added'],[both['added'][-1]])
        same = compare_approved(data,6,6)
        self.assertEqual(same['from'],same['to'])
        self.assertEqual(same['delta'],'0.00')
        self.assertEqual(same['added'],[])

    def test_no_guessing_from_draft_proposal_rejection_or_incomplete_timeline(self):
        data = negotiation()
        for before, after in ((1,4),(2,3),(4,7),(4,2),(0,4),(2,100),(True,4),('2',4),(2,4.0)):
            with self.subTest(before=before,after=after),self.assertRaises(ScopeError):
                compare_approved(data,before,after)
        missing_freeze = deepcopy(data)
        del missing_freeze['events'][1]
        with self.assertRaises(ScopeError):
            compare_approved(missing_freeze,2,4)
        missing_approval = deepcopy(data)
        del missing_approval['events'][3]
        with self.assertRaises(ScopeError):
            compare_approved(missing_approval,2,4)
        conflicting = deepcopy(data)
        conflicting['events'][3]['changeId'] = conflicting['changes'][1]['id']
        with self.assertRaises(ScopeError):
            compare_approved(conflicting,2,4)
        with self.assertRaises(ScopeError):
            compare_approved(snapshot(frozen=False),1,1)


class HistoricalApprovalTransportData(ScopeCase):
    def test_exact_milestone_report_is_read_only_even_with_newer_rejection(self):
        baseline = self.apply('PUT','/api/baseline',{'name':'Версии работ','currency':'USD','items':[
            {'label':'Сборка интерфейса','unit':'item','quantity':'3.00','rate':'100.01'},
        ]})
        source = baseline['baseline']['items'][0]['id']
        frozen = self.apply('POST','/api/freeze',{})
        pending = self.apply('POST','/api/changes',{'title':'Сократить объём','reason':'Условный пример.', 'items':[
            {'direction':'remove','baselineId':source,'quantity':'1.00'},
        ]})
        decision = self.apply('POST','/api/decision',{'id':pending['changes'][-1]['id'],'status':'approved'})
        other = self.apply('POST','/api/changes',{'title':'Редизайн','reason':'Не входит в этот проект.', 'items':[
            {'direction':'add','label':'Дополнительный шаблон','unit':'fixed','quantity':'1.00','rate':'751.01'},
        ]})
        current = self.apply('POST','/api/decision',{'id':other['changes'][-1]['id'],'status':'rejected'})
        meta = {'fromRevision':frozen['revision'],'toRevision':decision['revision']}
        checkpoint = self.app.checkpoint()
        for _ in range(2):
            comparison = self.apply('POST','/api/history/compare',meta,revision=current['revision'])
            self.assertEqual(comparison['revision'],current['revision'])
            result = comparison['comparison']
            self.assertEqual(result['from']['total'],'300.03')
            self.assertEqual(result['to']['total'],'200.02')
            self.assertEqual(result['delta'],'-100.01')
            self.assertEqual(result['added'],[{'id':pending['changes'][-1]['id'],'title':'Сократить объём',
                                              'decidedRevision':decision['revision'],'amount':'-100.01'}])
            self.assertNotIn('Редизайн',str(result))
            self.assertNotIn('751.01',str(result))
            self.assertEqual(self.app.checkpoint(),checkpoint)
            self.assertEqual(self.state(),current)
        unavailable = self.apply('POST','/api/history/compare',{**meta,'toRevision':current['revision']},status=409)
        self.assertEqual(unavailable['error'],'history-unavailable')
        stale = self.apply('POST','/api/history/compare',meta,revision=decision['revision'],status=409)
        self.assertEqual(stale['error'],'stale')
        self.apply('POST','/api/history/compare',{'fromRevision':meta['toRevision'],'toRevision':meta['fromRevision']},status=400)
        self.assertEqual(self.app.checkpoint(),checkpoint)
        self.app.stop()
        self.app.start()
        self.assertEqual(self.apply('POST','/api/history/compare',meta),comparison)
        self.assertEqual(self.app.checkpoint(),checkpoint)
