"""Independent Decimal quote model across reordered mixed-status work.

This oracle tests data semantics rather than reproducing service internals.
"""

from decimal import Decimal, ROUND_HALF_UP
import random
import unittest

from scope_composition import effective_scope
from scope_math import summarize
from test_scope_export_data import change, remove, row, snapshot

_CENT = Decimal('0.01')


def _decimal(value):
    return format(value, '.2f') if value else '0.00'


def _money(quantity, rate):
    return (Decimal(quantity) * Decimal(rate)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _scenario(rng, index):
    # Use small quantities and both common and awkward rates in all currencies.
    rates = ['0.00','0.01','0.02','0.05','2.05','99.90','1221.25','10000000.00']
    baseline = [row(100+j, f'Вариант {index} / {unit}', unit, str(qty), rng.choice(rates))
                for j,(unit,qty) in enumerate((('hour',Decimal(rng.randint(1,270))/100),
                                              ('item',Decimal(rng.randint(1,6))),('fixed',Decimal(1))))]
    balance = {item['id']:Decimal(item['quantity']) for item in baseline}
    full = balance.copy()
    expected = {}
    additions = {}
    changes = []
    deltas = {'approved':Decimal(0),'pending':Decimal(0),'rejected':Decimal(0)}
    statuses = ['proposed','rejected','approved']*3
    rng.shuffle(statuses)
    for i,status in enumerate(statuses):
        source = rng.choice(baseline)
        source_id = source['id']
        capacity = balance[source_id] if status == 'approved' else full[source_id]
        if source['unit'] == 'item':
            remove_qty = Decimal(rng.randint(0,int(capacity)))
        elif source['unit'] == 'fixed':
            remove_qty = capacity
        else:
            remove_qty = Decimal(rng.randint(0,int(capacity*100)))/100
        addition_qty = Decimal(rng.randint(1,401))/100
        addition_rate = rng.choice(rates)
        lines = [{'direction':'add',**row(200+2*i,f'Доп. время {i}','hour',str(addition_qty),addition_rate)}]
        actual = _money(addition_qty,addition_rate)
        if status == 'approved':
            additions[lines[0]['id']] = _decimal(addition_qty)
        if remove_qty:
            lines.append(remove(201+2*i,source,str(remove_qty)))
            if status == 'approved':
                # Independently determine cash retained from that original row,
                # before and after the quantity consumed in actual decision order.
                before = _money(balance[source_id],source['rate'])
                balance[source_id] -= remove_qty
                actual -= before - _money(balance[source_id],source['rate'])
            else:
                actual -= _money(remove_qty,source['rate'])
        entry = change(500+i,status,None if status=='proposed' else 4+i,lines,title=f'Поправка {i}',reason='Условный пример.')
        changes.append(entry)
        expected[entry['id']] = _decimal(actual)
        deltas['pending' if status == 'proposed' else status] += actual
    rng.shuffle(changes)
    gross = sum((_money(i['quantity'],i['rate']) for i in baseline),Decimal(0))
    return snapshot(baseline, changes, revision=20,currency=rng.choice(('RUB','USD','EUR'))), {
        'baseline':_decimal(gross),**{k:_decimal(v) for k,v in deltas.items()},
        'total':_decimal(gross+deltas['approved']),
        'byChange':expected,'removable':{key:_decimal(value) for key,value in balance.items()},
        'removableAdditions':additions,
    }


class LedgerCrossCheck(unittest.TestCase):
    def test_192_synthetic_groups_with_independent_decimal_oracle(self):
        rng = random.Random(3860)
        for index in range(192):
            data, expected = _scenario(rng,index)
            with self.subTest(index=index):
                outcome = summarize(data)
                self.assertEqual(outcome,expected)
                self.assertGreaterEqual(Decimal(outcome['total']),0)
                self.assertEqual(list(outcome['byChange']),[change['id'] for change in data['changes']])


    def test_192_synthetic_effective_projections_match_independent_decimal_model(self):
        rng = random.Random(3860)
        for index in range(192):
            data, expected = _scenario(rng,index)
            with self.subTest(index=index):
                composition = effective_scope(data)
                base_now = [(entry['id'], expected['removable'][entry['id']], entry['rate'])
                            for entry in data['baseline']['items'] if expected['removable'][entry['id']] != '0.00']
                additions_now = [(entry['id'], entry['quantity'], entry['rate'])
                                 for request in sorted((c for c in data['changes'] if c['status']=='approved'),
                                                       key=lambda c: c['decidedRevision'])
                                 for entry in request['items'] if entry['direction']=='add']
                expected_rows = base_now + additions_now
                rows = composition['items']
                self.assertEqual([r['id'] for r in rows],[entry[0] for entry in expected_rows])
                self.assertEqual([Decimal(r['amount']) for r in rows],[_money(qty,rate) for _,qty,rate in expected_rows])
                self.assertEqual(composition['total'],expected['total'])
                self.assertEqual(composition['baselineCount'],len(base_now))
                self.assertEqual(composition['additionCount'],len(additions_now))
