"""Prior approved additions are conservative removable sources, never future rows."""

from copy import deepcopy
import unittest

from scope_composition import effective_scope, render_scope_handoff
from scope_export import decode_backup, encode_backup, render_markdown
from scope_history import compare_approved
from scope_math import ScopeError, calculate_ledger, removal_source, summarize
from scope_qa_support import ScopeCase
from scope_store import validate_state
from test_scope_export_data import change, negotiation, remove, row, snapshot


def added_remove(seq, original, quantity):
    return {'id':f'{seq:032x}', 'direction':'remove', 'addedItemId':original['id'], 'quantity':quantity}


def event(revision, action, change_id=None):
    data = {'revision':revision, 'at':f'2026-12-17T17:55:{revision:02d}Z', 'action':action}
    return data if change_id is None else {**data,'changeId':change_id}


def fixture(*, last=True):
    base = row(1,'Изначальный час','hour','1.00','20.00')
    added = {'direction':'add',**row(2,'Новый согласованный час','hour','1.00','0.01')}
    origin = change(30,'approved',5,[added],title='Предложение отдельного времени',reason='Новая договорённость.')
    unrelated = change(31,'proposed',None,[{'direction':'add',**row(4,'Ещё час','hour','1.00','50.00')}],
                       title='Неутверждённое добавление',reason='Отдельный черновик.')
    first = change(32,'approved',7,[added_remove(3,added,'0.50')],title='Первые 30 минут',reason='Не требуется половина.')
    second = change(33,'approved' if last else 'proposed',9 if last else None,
                    [added_remove(5,added,'0.50'), remove(6,base,'0.25')],title='Снимаем остаток',reason='Согласовано другое.')
    chronology = [event(1,'baseline-updated'),event(2,'baseline-frozen'),event(3,'change-proposed',origin['id']),
                  event(4,'change-proposed',unrelated['id']),event(5,'change-approved',origin['id']),
                  event(6,'change-proposed',first['id']),event(7,'change-approved',first['id']),
                  event(8,'change-proposed',second['id'])]
    if last:
        chronology.append(event(9,'change-approved',second['id']))
    data = snapshot([base],[origin,unrelated,first,second],revision=len(chronology),currency='EUR',events=chronology)
    data['schema'] = 2
    return data


class AdditionReductionData(unittest.TestCase):
    def test_exact_credit_and_projection_on_original_and_added_sources(self):
        partial = fixture(last=False)
        origin, _, first, second = partial['changes']
        added = origin['items'][0]
        baseline = partial['baseline']['items'][0]
        result, _, amounts = calculate_ledger(partial)
        self.assertEqual(result['baseline'],'20.00')
        self.assertEqual(result['byChange'][origin['id']],'0.01')
        self.assertEqual(result['byChange'][first['id']],'0.00')
        self.assertEqual(result['byChange'][second['id']],'-5.01')  # paper estimate only
        self.assertEqual(result['total'],'20.01')
        self.assertEqual(result['removable'],{baseline['id']:'1.00'})
        self.assertEqual(result['removableAdditions'],{added['id']:'0.50'})
        self.assertEqual(amounts[first['id']][first['items'][0]['id']],'0.00')
        projected = effective_scope(partial)
        self.assertEqual([(i['source'],i['quantity'],i['amount']) for i in projected['items']],
                         [('baseline','1.00','20.00'),('approved-addition','0.50','0.01')])
        report = render_markdown(partial)
        self.assertIn('| Убрать | Новый согласованный час | ч | 0.50 | 0.01 | 0.00 |',report)

        full = fixture()
        outcome, _, amounts = calculate_ledger(full)
        self.assertEqual(outcome['removable'],{baseline['id']:'0.75'})
        self.assertEqual(outcome['removableAdditions'],{added['id']:'0.00'})
        self.assertEqual(outcome['byChange'][origin['id']],'0.01')  # prior approved allocations never drift
        self.assertEqual(outcome['byChange'][first['id']],'0.00')
        self.assertEqual(outcome['byChange'][second['id']],'-5.01')
        self.assertEqual(outcome['total'],'15.00')
        self.assertEqual(amounts[second['id']][second['items'][0]['id']],'-0.01')
        self.assertEqual(effective_scope(full)['additionCount'],0)
        self.assertNotIn(added['label'],render_scope_handoff(full,effective_scope(full)))

    def test_scope_and_history_before_approval_cannot_observe_later_cuts(self):
        data = fixture()
        original = deepcopy(data)
        basis = compare_approved(data,2,5)
        self.assertEqual(basis['from']['total'],'20.00')
        self.assertEqual(basis['to']['total'],'20.01')
        self.assertEqual(basis['delta'],'0.01')
        self.assertEqual([x['amount'] for x in basis['added']],['0.01'])
        first = compare_approved(data,5,7)
        self.assertEqual(first['delta'],'0.00')
        self.assertEqual(first['to']['total'],'20.01')
        last = compare_approved(data,7,9)
        self.assertEqual(last['delta'],'-5.01')
        self.assertEqual(last['to']['total'],'15.00')
        self.assertEqual(data,original)

    def test_no_future_rejected_same_or_cross_kind_source_and_no_unbounded_overdraw(self):
        original = fixture()
        for invalid in ('future','rejected','same','wrong_kind','duplicate','overdraw','pending','over_requested'):
            with self.subTest(case=invalid), self.assertRaises(ScopeError):
                data = deepcopy(original)
                origin, unrelated, _, second = data['changes']
                field = second['items'][0]
                if invalid == 'future':
                    origin['decidedRevision'] = 11
                elif invalid == 'rejected':
                    origin['status'] = 'rejected'
                elif invalid == 'same':
                    second['items'].append({'direction':'add',**row(40,'Свой дубль','hour','1.00','0.01')})
                    field['addedItemId'] = second['items'][-1]['id']
                elif invalid == 'wrong_kind':
                    field['baselineId'] = field.pop('addedItemId')
                elif invalid == 'duplicate':
                    second['items'].append(added_remove(40,origin['items'][0],'0.03'))
                elif invalid == 'overdraw':
                    field['quantity'] = '0.51'
                elif invalid == 'pending':
                    field['addedItemId'] = unrelated['items'][0]['id']
                elif invalid == 'over_requested':
                    field['quantity'] = '1.01'
                summarize(data)
        with self.assertRaises(ScopeError):
            removal_source({'addedItemId':'a','baselineId':'b'})

    def test_legacy_and_v2_exact_roundtrip_and_past_proposal_guard(self):
        old = negotiation()
        for entry in old['changes']:
            if not entry['reason']:
                entry['reason'] = 'Вымышленная причина.'
        old_bytes = encode_backup(old).encode('utf-8')
        self.assertEqual(decode_backup(old_bytes,validate_state),old)
        self.assertEqual(encode_backup(decode_backup(old_bytes,validate_state)).encode('utf-8'),old_bytes)
        data = fixture()
        payload = encode_backup(data).encode('utf-8')
        self.assertEqual(decode_backup(payload,validate_state),data)
        bad = deepcopy(data)
        # Both proposal events and valid terminal events remain, but the dependent
        # proposal now precedes approval of the source. It must not be accepted.
        first_proposal = bad['events'][5]
        unrelated_proposal = bad['events'][3]
        first_proposal['changeId'],unrelated_proposal['changeId'] = unrelated_proposal['changeId'],first_proposal['changeId']
        with self.assertRaises(ScopeError):
            decode_backup(encode_backup(bad),validate_state)
        bad = deepcopy(data)
        bad['schema'] = 1
        with self.assertRaises(ScopeError):
            decode_backup(encode_backup(bad),validate_state)


class AdditionReductionTransportData(ScopeCase):
    def test_hour_fraction_switches_schema_only_on_valid_new_kind_and_replays_after_restart(self):
        draft = self.apply('PUT','/api/baseline',{'name':'Две согласованные работы','currency':'USD','items':[
            {'label':'Две страницы','unit':'item','quantity':'2.00','rate':'9.99'},
        ]})
        base_id = draft['baseline']['items'][0]['id']
        agreed = self.apply('POST','/api/freeze',{})
        proposed = self.apply('POST','/api/changes',{'title':'Согласовать ещё час','reason':'Синтетическое добавление.', 'items':[
            {'direction':'add','label':'Дополнительный час','unit':'hour','quantity':'1.00','rate':'0.01'},
        ]})
        added = proposed['changes'][-1]
        added_id = added['items'][0]['id']
        cut = {'title':'Снять полчаса','reason':'Условное снятие в двух частях.','items':[
            {'direction':'remove','addedItemId':added_id,'quantity':'0.50'},
        ]}
        checkpoint = self.app.checkpoint()
        self.assertEqual(proposed['schema'],1)
        self.assertEqual(proposed['summary']['removableAdditions'],{})
        self.apply('POST','/api/changes',cut,status=400)
        self.assertEqual(self.app.checkpoint(),checkpoint)
        self.assertEqual(self.state(),proposed)

        origin = self.apply('POST','/api/decision',{'id':added['id'],'status':'approved'})
        self.assertEqual(origin['schema'],1)
        self.assertEqual(origin['summary']['total'],'19.99')
        self.assertEqual(origin['summary']['removableAdditions'],{added_id:'1.00'})
        self.assertEqual(decode_backup(self.app.checkpoint()[0],validate_state)['schema'],1)
        wrong_kind = {**cut,'items':[{'direction':'remove','baselineId':added_id,'quantity':'0.50'}]}
        prior = self.app.checkpoint()
        self.apply('POST','/api/changes',wrong_kind,status=400)
        self.apply('POST','/api/changes',{**cut,'items':[{'direction':'remove','baselineId':base_id,
                                                        'addedItemId':added_id,'quantity':'0.50'}]},status=400)
        self.assertEqual(self.app.checkpoint(),prior)

        proposal = self.apply('POST','/api/changes',cut)
        first = proposal['changes'][-1]
        self.assertEqual(proposal['schema'],2)
        self.assertEqual(proposal['summary']['pending'],'-0.01')
        checkpoint = self.app.checkpoint()
        preview = self.apply('POST','/api/decision/preview',{'id':first['id']})['preview']
        self.assertEqual(preview['changeAmount'],'0.00')
        self.assertEqual(preview['removableAdditions'],{added_id:'0.50'})
        self.assertEqual(self.app.checkpoint(),checkpoint)
        partial = self.apply('POST','/api/decision',{'id':first['id'],'status':'approved'})
        self.assertEqual(partial['summary']['removableAdditions'],preview['removableAdditions'])
        scope = self.apply('POST','/api/scope/current',{})['composition']
        self.assertEqual(scope['items'][-1]['quantity'],'0.50')
        self.assertEqual(scope['items'][-1]['amount'],'0.01')

        contest = self.apply('POST','/api/changes',{'title':'Снять чуть больше','reason':'Конкурирующий вариант.', 'items':[
            {'direction':'remove','addedItemId':added_id,'quantity':'0.51'},
        ]})['changes'][-1]
        checkpoint = self.app.checkpoint()
        blocked = self.apply('POST','/api/decision/preview',{'id':contest['id']},status=409)
        self.assertEqual(blocked['error'],'overdraw')
        self.apply('POST','/api/decision',{'id':contest['id'],'status':'approved'},status=409)
        self.assertEqual(self.app.checkpoint(),checkpoint)
        second = self.apply('POST','/api/changes',{'title':'Согласовать остаток','reason':'Снять час по частям и одну страницу.', 'items':[
            {'direction':'remove','addedItemId':added_id,'quantity':'0.50'},
            {'direction':'remove','baselineId':base_id,'quantity':'1.00'},
            {'direction':'add','label':'Проверка 15 мин','unit':'hour','quantity':'0.25','rate':'0.02'},
        ]})['changes'][-1]
        result = self.apply('POST','/api/decision',{'id':second['id'],'status':'approved'})
        self.assertEqual(result['summary']['total'],'10.00')
        self.assertEqual(result['summary']['byChange'][second['id']],'-9.99')
        self.assertEqual(result['summary']['removableAdditions'][added_id],'0.00')
        self.assertEqual(result['baseline'],agreed['baseline'])
        effective = self.apply('POST','/api/scope/current',{})['composition']
        self.assertEqual([(i['label'],i['amount']) for i in effective['items']], [('Две страницы','9.99'),('Проверка 15 мин','0.01')])
        historical = self.apply('POST','/api/history/compare',{'fromRevision':agreed['revision'],'toRevision':origin['revision']})['comparison']
        self.assertEqual(historical['to']['total'],'19.99')
        self.assertEqual(historical['delta'],'0.01')
        checkpoint = self.app.checkpoint()
        self.app.stop()
        self.app.start()
        self.assertEqual(self.state(),result)
        self.assertEqual(self.app.checkpoint(),checkpoint)
