"""Independent loopback checks: paper estimate versus the next accepted cent."""

from scope_qa_support import ScopeCase


class DecisionPreviewData(ScopeCase):
    def test_partial_removals_reprice_as_exact_same_revision_preview_without_writes(self):
        data = self.apply('PUT', '/api/baseline', {'name': 'Проверка дробей', 'currency': 'EUR', 'items': [
            {'label': 'Встреча на час', 'unit': 'hour', 'quantity': '1.00', 'rate': '0.01'},
            {'label': 'Подготовка', 'unit': 'fixed', 'quantity': '1.00', 'rate': '999.00'},
        ]})
        source = data['baseline']['items'][0]['id']
        self.apply('POST', '/api/freeze', {})
        second = self.apply('POST', '/api/changes', {'title':'Обновление формата', 'reason':'Вымышленный сценарий B.', 'items': [
            {'direction':'remove', 'baselineId':source, 'quantity':'0.50'},
            {'direction':'add','label':'Дополнительный интервал','unit':'hour','quantity':'0.25','rate':'0.02'},
        ]})['changes'][-1]
        competing = self.apply('POST','/api/changes',{'title':'Снять ещё 15 минут','reason':'Вымышленная альтернатива.', 'items': [
            {'direction':'remove','baselineId':source,'quantity':'0.25'},
        ]})['changes'][-1]
        ready = self.apply('POST','/api/changes',{'title':'Первые 30 минут','reason':'Вымышленный сценарий A.', 'items':[
            {'direction':'remove','baselineId':source,'quantity':'0.50'},
        ]})
        first = ready['changes'][-1]
        self.assertEqual(ready['summary']['byChange'][first['id']],'-0.01')
        checkpoint = self.app.checkpoint()
        for _ in range(2):
            receipt = self.apply('POST','/api/decision/preview',{'id':first['id']},revision=ready['revision'])
            self.assertEqual(receipt['revision'],ready['revision'])
            estimate = receipt['preview']
            self.assertEqual(estimate['id'],first['id'])
            self.assertEqual(estimate['changeAmount'],'0.00')
            self.assertEqual(estimate['currentTotal'],'999.01')
            self.assertEqual(estimate['nextTotal'],'999.01')
            self.assertEqual(estimate['removable'][source],'0.50')
            self.assertEqual(estimate['items'],{first['items'][0]['id']:'0.00'})
            self.assertEqual(self.app.checkpoint(),checkpoint)
            self.assertEqual(self.state(),ready)

        succeeded = self.apply('POST','/api/decision',{'id':first['id'],'status':'approved'},revision=ready['revision'])
        self.assertEqual(succeeded['summary']['byChange'][first['id']],estimate['changeAmount'])
        self.assertEqual(succeeded['summary']['total'],estimate['nextTotal'])
        latest = self.app.checkpoint()
        stale = self.apply('POST','/api/decision/preview',{'id':second['id']},revision=ready['revision'],status=409)
        self.assertEqual(stale['error'],'stale')
        terminal = self.apply('POST','/api/decision/preview',{'id':first['id']},revision=succeeded['revision'],status=409)
        self.assertEqual(terminal['error'],'already-decided')
        self.assertEqual(self.app.checkpoint(),latest)

        exact = self.apply('POST','/api/decision/preview',{'id':second['id']},revision=succeeded['revision'])['preview']
        self.assertEqual(exact['items'],{second['items'][0]['id']:'-0.01',second['items'][1]['id']:'0.01'})
        self.assertEqual(exact['currentTotal'],'999.01')
        self.assertEqual(exact['nextTotal'],'999.01')
        self.assertEqual(exact['removable'][source],'0.00')
        self.assertEqual(self.app.checkpoint(),latest)
        done = self.apply('POST','/api/decision',{'id':second['id'],'status':'approved'},revision=succeeded['revision'])
        self.assertEqual(done['summary']['byChange'][second['id']],exact['changeAmount'])
        self.assertEqual(done['summary']['total'],exact['nextTotal'])
        self.assertEqual(done['summary']['removable'],exact['removable'])
        self.assertEqual(done['baseline'],ready['baseline'])
        latest = self.app.checkpoint()
        overdraw = self.apply('POST','/api/decision/preview',{'id':competing['id']},revision=done['revision'],status=409)
        self.assertEqual(overdraw['error'],'overdraw')
        self.assertEqual(self.app.checkpoint(),latest)
        self.assertEqual(self.state(),done)
