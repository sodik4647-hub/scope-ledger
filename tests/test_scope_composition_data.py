"""Pure current-scope projection and narrow handoff tests."""

from copy import deepcopy
import unittest

from scope_qa_support import ScopeCase
from scope_composition import effective_scope, render_scope_handoff
from scope_math import ScopeError
from test_scope_export_data import change, negotiation, remove, row, snapshot


class EffectiveCompositionData(unittest.TestCase):
    def test_only_remaining_and_approved_addition_reconcile_current_quote(self):
        data = negotiation()
        original = deepcopy(data)
        plan = effective_scope(data)
        self.assertEqual(plan['currency'],'RUB')
        self.assertEqual(plan['total'],'31500.45')
        self.assertEqual(plan['baselineCount'],2)
        self.assertEqual(plan['additionCount'],1)
        self.assertEqual([item['label'] for item in plan['items']],['Сетка','Разработка','Интерактивное меню'])
        self.assertEqual([item['amount'] for item in plan['items']],['12000.00','12750.00','6750.45'])
        self.assertEqual(plan['items'][0]['source'],'baseline')
        self.assertNotIn('changeId',plan['items'][0])
        self.assertEqual(plan['items'][-1]['source'],'approved-addition')
        self.assertEqual(plan['items'][-1]['changeId'],data['changes'][0]['id'])
        scoped = render_scope_handoff(data,plan)
        for text in ('Пересмотр меню','Необязательная интеграция','Не в этой версии','Больше категорий.',data['changes'][0]['id']):
            self.assertNotIn(text,scoped)
        self.assertIn('не счёт на оплату и не подписанный договор',scoped)
        self.assertIn('**Итого: 31500.45 RUB.**',scoped)
        self.assertEqual(data,original)

    def test_partial_remnant_keeps_actual_cent_and_zero_rate_terms(self):
        source = row(1,'Встреча на час','hour','1.00','0.01')
        free = row(2,'Проверка данных | [демо]','fixed','1.00','0.00')
        new = {'direction':'add',**row(3,'Дополнительный интервал','hour','0.25','0.02')}
        later = change(30,'approved',8,[new],title='Вторая по подтверждению')
        earlier = change(31,'approved',7,[remove(21,source,'0.5')],title='Первое снятие')
        data = snapshot([source,free],[later,earlier],revision=8,currency='EUR')
        effective = effective_scope(data)
        self.assertEqual([(i['quantity'],i['amount']) for i in effective['items']],[('0.50','0.01'),('1.00','0.00'),('0.25','0.01')])
        self.assertEqual(effective['total'],'0.02')
        markdown = render_scope_handoff(data,effective)
        self.assertIn('| Проверка данных &#124; &#91;демо&#93; | работа | 1.00 | 0.00 | 0.00 |',markdown)
        self.assertNotIn('Первое снятие',markdown)
        self.assertNotIn('Вторая по подтверждению',markdown)

    def test_addition_order_follows_real_decisions_and_original_proposal_order_is_immutable(self):
        source = row(1,'База','item','1.00','5.00')
        late = change(30,'approved',7,[{'direction':'add',**row(20,'Позже','item','2.00','1.05')}])
        first = change(31,'approved',6,[{'direction':'add',**row(21,'Раньше A','hour','0.25','2.00')},
                                       {'direction':'add',**row(22,'Раньше B','fixed','1.00','3.00')}])
        data = snapshot([source],[late,first],revision=7)
        effective = effective_scope(data)
        self.assertEqual([item['label'] for item in effective['items']],['База','Раньше A','Раньше B','Позже'])
        self.assertEqual(effective['additionCount'],3)
        self.assertEqual(effective['total'],'10.60')
        self.assertEqual([c['id'] for c in data['changes']],[late['id'],first['id']])

    def test_full_removal_zero_scope_and_pre_freeze_is_unavailable(self):
        source = row(1,'Встреча','hour','1.00','0.01')
        removed = change(30,'approved',4,[remove(21,source,'1.00')])
        data = snapshot([source],[removed],revision=4)
        effective = effective_scope(data)
        self.assertEqual(effective,{'currency':'RUB','total':'0.00','baselineCount':0,'additionCount':0,'items':[]})
        self.assertIn('Нет действующих позиций.',render_scope_handoff(data,effective))
        draft = snapshot([source],frozen=False,revision=1)
        with self.assertRaises(ScopeError):
            effective_scope(draft)


class EffectiveCompositionTransportData(ScopeCase):
    def test_api_download_matches_current_quote_and_keeps_history_out(self):
        draft = self.apply('PUT','/api/baseline',{'name':'Услуги для кафе','currency':'EUR','items':[
            {'label':'Доступный час','unit':'hour','quantity':'1.00','rate':'0.01'},
            {'label':'Снятая работа','unit':'fixed','quantity':'1.00','rate':'20.00'},
        ]})
        first, second = [item['id'] for item in draft['baseline']['items']]
        draft_checkpoint = self.app.checkpoint()
        self.apply('POST','/api/scope/current',{},status=409)
        self.assertEqual(self.app.checkpoint(),draft_checkpoint)
        self.apply('POST','/api/freeze',{})
        pending = self.apply('POST','/api/changes',{'title':'Внутреннее имя заявки','reason':'Внутреннее объяснение.', 'items':[
           {'direction':'remove','baselineId':first,'quantity':'0.50'},
           {'direction':'remove','baselineId':second,'quantity':'1.00'},
           {'direction':'add','label':'Дополнительные 15 минут','unit':'hour','quantity':'0.25','rate':'0.02'},
        ]})
        approved_id = pending['changes'][-1]['id']
        self.apply('POST','/api/decision',{'id':approved_id,'status':'approved'})
        current = self.apply('POST','/api/changes',{'title':'Не согласовано','reason':'Не выносится в справку.','items':[
            {'direction':'add','label':'Открытая позиция','unit':'item','quantity':'3.00','rate':'100.00'},
        ]})
        checkpoint = self.app.checkpoint()
        data = self.apply('POST','/api/scope/current',{})
        self.assertEqual(data['revision'],current['revision'])
        composition = data['composition']
        self.assertEqual(composition['total'],current['summary']['total'])
        self.assertEqual(composition['total'],'0.02')
        self.assertEqual([item['label'] for item in composition['items']],['Доступный час','Дополнительные 15 минут'])
        self.assertEqual([item['amount'] for item in composition['items']],['0.01','0.01'])
        status, headers, raw = self.app.request('POST','/api/scope/current',{'revision':current['revision'],'format':'markdown'})
        self.assertEqual(status,200)
        self.assertIn('scope-ledger-current-scope.md',headers.get('content-disposition',''))
        self.assertIn('text/markdown',headers.get('content-type',''))
        exported = raw.decode('utf-8')
        self.assertIn('**Итого: 0.02 EUR.**',exported)
        for forbidden in ('Снятая работа','Открытая позиция','Внутреннее имя заявки','Внутреннее объяснение.',
                          'Не согласовано','Не выносится в справку.',approved_id,first,second):
            self.assertNotIn(forbidden,exported)
        self.assertEqual(self.app.checkpoint(),checkpoint)
        self.assertEqual(self.state(),current)
        self.apply('POST','/api/scope/current',{'format':'csv'},status=400)
        stale = self.apply('POST','/api/scope/current',{},revision=draft['revision'],status=409)
        self.assertEqual(stale['error'],'stale')
        self.assertEqual(self.app.checkpoint(),checkpoint)
