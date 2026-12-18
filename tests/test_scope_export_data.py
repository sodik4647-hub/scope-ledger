"""Data tests separate from operator/API/Chromium fixture ownership."""

from copy import deepcopy
import json
import unittest

from scope_export import MAX_BACKUP_BYTES, decode_backup, encode_backup, render_markdown, version_diff
from scope_math import ScopeError, calculate_ledger, normalize_quantity, normalize_rate, summarize


def row(seq, label, unit, quantity, rate):
    return {'id': f'{seq:032x}', 'label': label, 'unit': unit, 'quantity': quantity, 'rate': rate}


def remove(seq, source, quantity):
    return {'id': f'{seq:032x}', 'direction': 'remove', 'baselineId': source['id'], 'quantity': quantity}


def change(seq, status, decision, rows, title='Запрос', reason=''):
    return {'id': f'{seq:032x}', 'title': title, 'reason': reason, 'status': status,
            'decidedRevision': decision, 'items': rows}


def snapshot(rows=(), changes=(), *, revision=0, frozen=True, name='Сайт кафе «Угол»', currency='RUB', events=()):
    return {'schema': 1, 'revision': revision, 'project': {'name': name, 'currency': currency},
            'baseline': {'frozen': frozen, 'items': list(rows)}, 'changes': list(changes), 'events': list(events)}


def negotiation():
    design = row(1, 'Сетка', 'fixed', '1.00', '12000.00')
    dev = row(2, 'Разработка', 'hour', '8.50', '1500.00')
    menu = row(3, 'Меню', 'item', '1.00', '5000.00')
    replacement = {'direction': 'add', **row(4, 'Интерактивное меню', 'item', '1.00', '6750.45')}
    optional = {'direction': 'add', **row(5, 'Подключение', 'hour', '2.25', '1500.00')}
    not_now = {'direction': 'add', **row(6, 'Фильтры запроса', 'item', '1.00', '2750.20')}
    approve = change(11, 'approved', 4, [remove(7, menu, '1.00'), replacement], 'Пересмотр меню', 'Больше категорий.')
    pending = change(12, 'proposed', None, [optional], 'Необязательная интеграция')
    reject = change(13, 'rejected', 7, [not_now], 'Не в этой версии')
    events = [{'revision': 1, 'at': '2026-12-17T22:00:00Z', 'action': 'baseline-updated'},
              {'revision': 2, 'at': '2026-12-17T22:00:01Z', 'action': 'baseline-frozen'},
              {'revision': 3, 'at': '2026-12-17T22:00:02Z', 'action': 'change-proposed', 'changeId': approve['id']},
              {'revision': 4, 'at': '2026-12-17T22:00:03Z', 'action': 'change-approved', 'changeId': approve['id']},
              {'revision': 5, 'at': '2026-12-17T22:00:04Z', 'action': 'change-proposed', 'changeId': pending['id']},
              {'revision': 6, 'at': '2026-12-17T22:00:05Z', 'action': 'change-proposed', 'changeId': reject['id']},
              {'revision': 7, 'at': '2026-12-17T22:00:06Z', 'action': 'change-rejected', 'changeId': reject['id']}]
    return snapshot([design, dev, menu], [approve, pending, reject], revision=7, events=events)


class LedgerSemantics(unittest.TestCase):
    def test_normal_negotiation_totals_are_exact_by_status_and_line(self):
        data = negotiation()
        original = deepcopy(data)
        totals, base_amounts, line_amounts = calculate_ledger(data)
        self.assertEqual(totals['baseline'], '29750.00')
        self.assertEqual(totals['approved'], '1750.45')
        self.assertEqual(totals['pending'], '3375.00')
        self.assertEqual(totals['rejected'], '2750.20')
        self.assertEqual(totals['total'], '31500.45')
        self.assertEqual(list(totals['removable'].values()), ['1.00', '8.50', '0.00'])
        self.assertEqual(list(totals['byChange'].values()), ['1750.45', '3375.00', '2750.20'])
        self.assertEqual(list(base_amounts.values()), ['12000.00', '12750.00', '5000.00'])
        approved = data['changes'][0]
        self.assertEqual(list(line_amounts[approved['id']].values()), ['-5000.00', '6750.45'])
        self.assertEqual(data, original)

    def test_half_cent_credits_use_decision_not_proposal_order(self):
        original = row(1, 'Минимальное время', 'hour', '1.00', '0.01')
        first_proposed = change(6, 'approved', 6, [remove(2, original, '0.50')])
        first_approved = change(7, 'approved', 5, [remove(3, original, '0.50')])
        pending = change(8, 'proposed', None, [remove(4, original, '0.20')])
        rejected = change(9, 'rejected', 4, [remove(5, original, '0.75')])
        data = snapshot([original], [first_proposed, first_approved, pending, rejected], revision=7)
        totals = summarize(data)
        self.assertEqual(totals['baseline'], '0.01')
        self.assertEqual(totals['approved'], '-0.01')
        self.assertEqual(totals['total'], '0.00')
        self.assertEqual(totals['byChange'][first_approved['id']], '0.00')
        self.assertEqual(totals['byChange'][first_proposed['id']], '-0.01')
        self.assertEqual(totals['byChange'][rejected['id']], '-0.01')
        self.assertEqual(totals['removable'][original['id']], '0.00')

    def test_final_tranche_allocates_last_cent_without_double_count(self):
        base = row(1, 'Настройка демо', 'hour', '1.00', '0.01')
        parts = ('0.10', '0.10', '0.25', '0.55')
        proposals = [change(10 + i, 'proposed', None, [remove(20 + i, base, part)])
                     for i, part in enumerate(parts)]
        data = snapshot([base], proposals[::-1], revision=6)
        for index, (expected_delta, expected_remain) in enumerate((('0.00','0.90'), ('0.00','0.80'), ('0.00','0.55'), ('-0.01','0.00'))):
            target = proposals[index]
            # Apply in explicit approval order, opposite request creation order.
            target.update(status='approved', decidedRevision=7 + index)
            result = summarize(data)
            self.assertEqual(result['byChange'][target['id']], expected_delta)
            self.assertEqual(result['removable'][base['id']], expected_remain)
            self.assertEqual(result['total'], '0.01' if index < 3 else '0.00')

    def test_approval_exhaustion_and_unknown_source_controlled(self):
        original = row(1, 'Локальная правка', 'hour', '1.50', '3.25')
        already = change(6, 'approved', 4, [remove(2, original, '1.00')])
        second = change(7, 'proposed', None, [remove(3, original, '1.00')])
        data = snapshot([original], [already, second], revision=5)
        normal = summarize(data)
        self.assertEqual(normal['removable'][original['id']], '0.50')
        self.assertEqual(normal['pending'], '-3.25')
        exhausted = deepcopy(data)
        exhausted['changes'][1].update(status='approved', decidedRevision=6)
        with self.assertRaises(ScopeError):
            summarize(exhausted)
        missing = deepcopy(data)
        missing['changes'][1]['items'][0]['baselineId'] = 'f' * 32
        with self.assertRaises(ScopeError):
            summarize(missing)
        duplicate = deepcopy(data)
        duplicate['changes'][1]['items'].append(remove(9, original, '0.25'))
        with self.assertRaises(ScopeError):
            summarize(duplicate)

    def test_units_and_extents_follow_exact_decimal_boundaries(self):
        self.assertEqual(normalize_quantity('1,75', 'hour'), '1.75')
        self.assertEqual(normalize_quantity('100000', 'item'), '100000.00')
        self.assertEqual(normalize_quantity('0001', 'fixed'), '1.00')
        self.assertEqual(normalize_rate('10000000'), '10000000.00')
        self.assertEqual(normalize_rate('0.00'), '0.00')
        for number, unit in [('0', 'hour'), ('100000.01', 'item'), ('1.01', 'item'), ('2', 'fixed'), ('1', 'day')]:
            with self.subTest(number=number, unit=unit), self.assertRaises(ScopeError):
                normalize_quantity(number, unit)
        with self.assertRaises(ScopeError):
            normalize_rate('10000000.01')


class ExactBackupAndReports(unittest.TestCase):
    def test_utf8_json_round_trip_and_default_no_computed_values(self):
        data = negotiation()
        data['changes'][0]['reason'] = 'Шрифт «Кафе🙂»\nНовая строка; кавычка "'
        raw = encode_backup({**data, 'summary': summarize(data)})
        self.assertEqual(raw, encode_backup(data))
        self.assertIn('Кафе🙂', raw)
        self.assertNotIn('"summary"', raw)
        self.assertEqual(decode_backup(raw.encode('utf-8'), lambda parsed: parsed), data)
        self.assertEqual(decode_backup('\ufeff' + raw, lambda parsed: parsed), data)
        self.assertEqual(decode_backup(b'\xef\xbb\xbf' + raw.encode('utf-8'), lambda parsed: parsed), data)

    def test_backup_catches_ambiguous_and_ill_formed_json_before_validation(self):
        invalid = [b'\xff', '{', '[]', '{"revision": 0, "revision": 4}', '{"x": NaN}', '{"x":"\\ud800"}',
                   '[' * 1200 + '0' + ']' * 1200, b'x' * (MAX_BACKUP_BYTES + 1)]
        for raw in invalid:
            with self.subTest(case=repr(raw)[:80]), self.assertRaises(ScopeError):
                decode_backup(raw, lambda _: self.fail('Parsed malformed data'))
        with self.assertRaises(ScopeError):
            encode_backup({'item': '\ud800'})

    def test_version_diff_tracks_id_reorder_change_and_project_currency(self):
        before = snapshot([row(1, 'Набросок', 'fixed', '1.00', '100.00'), row(2, 'Вёрстка', 'hour', '1.00', '120.00')],
                          revision=1, frozen=False)
        after = deepcopy(before)
        after['revision'] = 2
        after['baseline']['items'].reverse()
        after['baseline']['items'][1]['label'] = 'Макет'
        after['baseline']['items'].append(row(3, 'Правки', 'hour', '0.25', '120.00'))
        diff = version_diff(before, after)
        self.assertEqual(diff['fromRevision'], 1)
        self.assertEqual(diff['toRevision'], 2)
        self.assertTrue(diff['baseline']['orderChanged'])
        self.assertEqual(diff['baseline']['updated'][0]['fields'], ['label'])
        self.assertEqual(diff['baseline']['added'][0]['label'], 'Правки')
        self.assertEqual(diff['amounts']['total']['delta'], '30.00')
        diff['baseline']['added'][0]['label'] = 'копия'
        self.assertEqual(after['baseline']['items'][-1]['label'], 'Правки')
        after['project']['currency'] = 'USD'
        noncomparable = version_diff(before, after)
        self.assertIsNone(noncomparable['amounts']['total']['delta'])
        self.assertEqual(noncomparable['project']['currency'], {'before': 'RUB', 'after': 'USD'})

    def test_frozen_diff_preserves_baseline_and_shows_terminal_decision(self):
        after = negotiation()
        before = deepcopy(after)
        before['revision'] = 6
        before['changes'][-1].update(status='proposed', decidedRevision=None)
        before['events'].pop()
        diff = version_diff(before, after)
        self.assertEqual(diff['baseline'], {'frozen': {'before': True, 'after': True}, 'added': [], 'removed': [], 'updated': [], 'orderChanged': False})
        self.assertEqual(diff['amounts']['total']['delta'], '0.00')
        self.assertEqual(diff['amounts']['pending']['delta'], '-2750.20')
        self.assertEqual(diff['changes']['updated'][0]['fields'], ['decidedRevision', 'status'])

    def test_markdown_is_signed_amount_report_but_never_signed_agreement(self):
        data = negotiation()
        data['project']['name'] += ' | [черновик]'
        data['changes'][0]['reason'] = 'Первый вариант.\n```\nУточнение | строка.'
        report = render_markdown(data)
        self.assertIn('Сайт кафе «Угол» &#124; &#91;черновик&#93;', report)
        self.assertIn('не подписанный договор и не счёт', report)
        self.assertIn('| Текущая смета | 31500.45 RUB |', report)
        self.assertIn('| Открытые запросы (оценка, вне итога) | 3375.00 RUB |', report)
        self.assertIn('| Убрать | Меню | шт. | 1.00 | 5000.00 | -5000.00 |', report)
        self.assertIn('````\nПервый вариант.\n```\nУточнение | строка.\n````', report)
        self.assertIn('Изменение одобрено · Пересмотр меню', report)
        self.assertNotIn(data['changes'][0]['id'], report)


if __name__ == '__main__':
    unittest.main()
