"""Independent multi-source Decimal oracle and on-disk recovery for V6."""

from decimal import Decimal
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import json

from scope_composition import effective_scope
from scope_export import decode_backup, encode_backup
from scope_history import compare_approved
from scope_math import summarize
from scope_store import ScopeStore, validate_state
from test_scope_added_removal_data import added_remove, event, fixture
from test_scope_export_data import change, remove, row, snapshot
from test_scope_oracle_data import _decimal, _money


def scenario(rng, index):
    currency = ('USD','EUR','RUB')[index % 3]
    rates = ['0.01','0.02','0.03','0.05','0.50','17.47','455.99']
    qty = ['0.51','0.50','1.00','1.55','2.03','4.90']
    baseline = [row(100+j,f'Вымышленная базовая строка {j}','hour',rng.choice(qty),rng.choice(rates)) for j in range(2)]
    origin_rows = [{'direction':'add',**row(110+j,f'Согласованное расширение {j}','hour',rng.choice(qty),rng.choice(rates))} for j in range(4)]
    origins = [change(210+j,'approved',None,[item],title=f'Дополнение {j}',reason='Синтетическое дополнение.') for j,item in enumerate(origin_rows)]
    events = [event(1,'baseline-updated'),event(2,'baseline-frozen')]
    quote = sum((_money(i['quantity'],i['rate']) for i in baseline),Decimal(0))
    checkpoints, amounts, approved = {2:_decimal(quote)}, {}, {}
    for origin in origins:
        events.append(event(len(events)+1,'change-proposed',origin['id']))
    order = list(range(4))
    rng.shuffle(order)
    if order == list(range(4)):
        order.reverse()
    for j in order:
        entry, item = origins[j], origin_rows[j]
        decision = len(events)+1
        entry['decidedRevision'] = decision
        events.append(event(decision,'change-approved',entry['id']))
        nominal = _money(item['quantity'],item['rate'])
        quote += nominal
        checkpoints[decision] = _decimal(quote)
        amounts[entry['id']] = _decimal(nominal)
        approved[decision] = (entry['id'],_decimal(nominal))

    remaining = {i['id']:Decimal(i['quantity']) for i in baseline+origin_rows}
    original = remaining.copy()
    corrections, deltas = [], []
    for j,status in enumerate(['approved','proposed','approved','rejected','approved']):
        delta, lines = Decimal(0), []
        # Every approval targets at least two of four approved additions; a
        # legacy baseline cut may participate in exactly the same request.
        targets = rng.sample(origin_rows,2) + ([rng.choice(baseline)] if index % 2 == 0 else [])
        for k,item in enumerate(targets):
            target = item['id']
            available = remaining[target] if status == 'approved' else original[target]
            if available <= 0:
                continue
            step = Decimal(rng.randint(1,max(1,int(available*100)//2)))/100
            creator = added_remove if item in origin_rows else remove
            lines.append(creator(150+j*4+k,item,_decimal(step)))
            if status == 'approved':
                before = _money(remaining[target],item['rate'])
                remaining[target] -= step
                delta -= before - _money(remaining[target],item['rate'])
            else:
                delta -= _money(step,item['rate'])
        entry = change(220+j,status,None,lines,title=f'Поправка {j}',reason='Синтетическая поправка.')
        corrections.append(entry)
        deltas.append(delta)
        amounts[entry['id']] = _decimal(delta)
    creation_order = corrections[:]
    rng.shuffle(creation_order)
    for entry in creation_order:
        events.append(event(len(events)+1,'change-proposed',entry['id']))
    for entry,delta in zip(corrections,deltas):
        status = entry['status']
        if status == 'proposed':
            continue
        decision = len(events)+1
        entry['decidedRevision'] = decision
        events.append(event(decision,'change-'+status,entry['id']))
        if status == 'approved':
            quote += delta
            checkpoints[decision] = _decimal(quote)
            approved[decision] = (entry['id'],_decimal(delta))
    state = snapshot(baseline,origins+creation_order,revision=len(events),currency=currency,events=events)
    state['schema'] = 2
    return state,origin_rows,remaining,quote,amounts,checkpoints,approved


class MixedAdditionOracle(unittest.TestCase):
    def test_128_groups_multi_source_partial_removals_and_old_checkpoint_ledgers(self):
        rng = random.Random(51829211)
        for index in range(128):
            state,origins,balances,total,amounts,checkpoints,approved = scenario(rng,index)
            with self.subTest(case=index,currency=state['project']['currency']):
                self.assertEqual(validate_state(state),state)
                summary = summarize(state)
                self.assertEqual(summary['byChange'],amounts)
                self.assertEqual(summary['removableAdditions'],{item['id']:_decimal(balances[item['id']]) for item in origins})
                self.assertEqual(summary['total'],_decimal(total))
                composition = effective_scope(state)
                self.assertEqual(composition['total'],_decimal(total))
                for item in composition['items']:
                    self.assertEqual(item['quantity'],_decimal(balances[item['id']]))
                    self.assertEqual(item['amount'],_decimal(_money(balances[item['id']],item['rate'])))
                revisions = list(checkpoints)
                for a,b in zip(revisions,revisions[1:]):
                    comparison = compare_approved(state,a,b)
                    self.assertEqual(comparison['from']['total'],checkpoints[a])
                    self.assertEqual(comparison['to']['total'],checkpoints[b])
                    self.assertEqual([(i['id'],i['amount']) for i in comparison['added']],[approved[b]])
                early = compare_approved(state,2,revisions[4])
                self.assertEqual(early['to']['total'],checkpoints[revisions[4]])
                self.assertEqual([x['id'] for x in early['added']],[appr[0] for _,appr in sorted(approved.items())][:4])


class ExactRestoreSchemas(unittest.TestCase):
    def test_actual_backup_cli_restores_both_schemas_without_mutating_sources(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            v1 = fixture()
            v1.update(schema=1,revision=5,events=v1['events'][:5],changes=v1['changes'][:2])
            v2 = fixture()
            for version,data in ((1,v1),(2,v2)):
                with self.subTest(version=version):
                    serialized = encode_backup(data).encode('utf-8')
                    source = folder/f'схема-{version}.json'
                    target = folder/f'точная-копия-{version}.json'
                    source.write_bytes(serialized)
                    command = [sys.executable,'-B',str(root/'server.py'),'restore-backup',str(source),'--db',str(target)]
                    run = subprocess.run(command,text=True,capture_output=True,check=True,timeout=10)
                    self.assertEqual(json.loads(run.stdout)['schema'],version)
                    self.assertEqual(source.read_bytes(),serialized)
                    self.assertEqual(target.read_bytes(),serialized)
                    self.assertEqual(decode_backup(target.read_bytes(),validate_state),data)
                    with ScopeStore(target) as opened:
                        self.assertEqual(opened.get()['summary'],summarize(data))
                    rerun = subprocess.run(command,text=True,capture_output=True,timeout=10)
                    self.assertNotEqual(rerun.returncode,0)
                    self.assertEqual(target.read_bytes(),serialized)
            # Merely opening a human-formatted v1 workspace is not an implicit
            # migration or reserialization; even formatting/mtime stay intact.
            hand = (json.dumps(v1,ensure_ascii=False,indent=3)+'\r\n').encode('utf-8')
            source = folder/'старый-файл-с-форматированием.json'
            source.write_bytes(hand)
            before = (source.read_bytes(),source.stat().st_mtime_ns)
            with ScopeStore(source) as opened:
                self.assertEqual(opened.get()['schema'],1)
                self.assertEqual(opened.backup(),encode_backup(v1))
            self.assertEqual((source.read_bytes(),source.stat().st_mtime_ns),before)
