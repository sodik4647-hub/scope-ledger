"""Private file/storage replay of exact cents across a real negotiation."""

from pathlib import Path
import tempfile
import unittest

from scope_export import decode_backup, version_diff
from scope_history import compare_approved
from scope_store import MAX_EVENTS, Rejected, ScopeStore, validate_state


class PersistedReplay(unittest.TestCase):
    def test_fractional_approvals_spend_one_cent_once_then_replay_from_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            active = Path(temporary) / 'active.json'
            clone = Path(temporary) / 'inspected-copy.json'
            with ScopeStore(active) as store:
                initial = store.put_baseline(0, 'Настройка демо', 'EUR', [
                    {'label': 'Встреча на час', 'unit': 'hour', 'quantity': '1,0', 'rate': '0,01'},
                ])
                original = initial['baseline']['items'][0]
                state = store.freeze(initial['revision'])
                before_requests = state
                amount_by_title = [('Малый объём A', '0.10'), ('Малый объём B', '0.10'),
                                   ('Промежуточный объём', '0.25'), ('Остаток', '0.55')]
                for title, quantity in reversed(amount_by_title + [('Сверх общего остатка позже', '0.01')]):
                    state = store.propose(state['revision'], title, f'{title}: вымышленное основание.\nОбсуждено.', [
                        {'direction': 'remove', 'baselineId': original['id'], 'quantity': quantity},
                    ])
                identities = {change['title']: change['id'] for change in state['changes']}
                before_final = None
                for index, (title, _) in enumerate(amount_by_title):
                    if index == 3:
                        before_final = state
                    state = store.decide(state['revision'], identities[title], 'approved')
                    self.assertEqual(state['summary']['byChange'][identities[title]], '-0.01' if index == 3 else '0.00')
                    self.assertEqual(state['summary']['removable'][original['id']], ('0.90', '0.80', '0.55', '0.00')[index])
                    self.assertEqual(state['baseline'], before_requests['baseline'])
                self.assertEqual(state['summary']['total'], '0.00')
                persisted = active.read_bytes()
                with self.assertRaises(Rejected) as overdraw:
                    store.decide(state['revision'], identities['Сверх общего остатка позже'], 'approved')
                self.assertEqual(overdraw.exception.code, 'overdraw')
                self.assertEqual(active.read_bytes(), persisted)
                self.assertEqual(store.get(), state)

                self.assertEqual(decode_backup(persisted, validate_state)['baseline'], before_requests['baseline'])
                diff = version_diff(before_final, state)
                self.assertEqual(diff['amounts']['total']['delta'], '-0.01')
                self.assertEqual(diff['baseline']['updated'], [])
                self.assertEqual(diff['changes']['updated'][0]['id'], identities['Остаток'])
                self.assertEqual(persisted, store.backup().encode('utf-8'))
                clone.write_bytes(persisted)
                current_report = store.report()
                self.assertIn('| Текущая смета | 0.00 EUR |', current_report)
                self.assertIn('| Убрать | Встреча на час | ч | 0.55 | 0.01 | -0.01 |', current_report)

            for path in (active, clone):
                with self.subTest(path=path.name), ScopeStore(path) as reopened:
                    self.assertEqual(reopened.get(), state)
                    self.assertEqual(reopened.report(), current_report)
                    self.assertEqual(reopened.backup().encode('utf-8'), persisted)


class RetainedTimelineReplay(unittest.TestCase):
    def test_listener_keeps_freeze_and_approval_when_early_draft_history_rolls_off(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'many-draft-versions.json'
            with ScopeStore(path) as store:
                state = store.get()
                first_id = None
                for index in range(MAX_EVENTS+4):
                    rate_line = {'label':f'Позиция после обсуждения №{index+1}','unit':'hour','quantity':'2.00','rate':'10.10'}
                    if first_id is not None:
                        rate_line['id'] = first_id
                    state = store.put_baseline(state['revision'],'Проверка длинного журнала','RUB',[rate_line])
                    first_id = state['baseline']['items'][0]['id']
                self.assertEqual(len(state['events']),MAX_EVENTS)
                self.assertEqual(state['events'][0]['revision'],5)
                pre_freeze_checkpoint = path.read_bytes()
            with ScopeStore(path) as store:
                self.assertEqual(store.get(),state)
                self.assertEqual(path.read_bytes(),pre_freeze_checkpoint)
                frozen = store.freeze(state['revision'])
                proposal = store.propose(frozen['revision'],'Уменьшить время','Вымышленный сценарий с долгим черновиком.',[
                    {'direction':'remove','baselineId':first_id,'quantity':'0.50'},
                ])
                approved = store.decide(proposal['revision'],proposal['changes'][0]['id'],'approved')
                self.assertEqual(len(approved['events']),MAX_EVENTS)
                self.assertEqual(approved['events'][0]['revision'],8)
                checkpoint = path.read_bytes()
            with ScopeStore(path) as store:
                self.assertEqual(store.get(),approved)
                comparison = compare_approved(store.get(),frozen['revision'],approved['revision'])
                self.assertEqual(comparison['from']['total'],'20.20')
                self.assertEqual(comparison['to']['total'],'15.15')
                self.assertEqual(comparison['delta'],'-5.05')
                self.assertEqual(path.read_bytes(),checkpoint)


if __name__ == '__main__':
    unittest.main()
