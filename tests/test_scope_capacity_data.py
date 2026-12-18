"""Full-width legal v1 snapshot verifies storage and API document headroom."""

import unittest

from scope_export import MAX_BACKUP_BYTES, decode_backup, encode_backup
from scope_math import summarize
from scope_store import validate_state


def _wide(seed, size):
    return '🪐' * (size - len(str(seed))) + str(seed)


def _entry(index):
    return {'id': f'{index:032x}', 'label': _wide(index, 120), 'unit': 'hour',
            'quantity': '100000.00', 'rate': '10000000.00'}


def maximum_snapshot():
    """Use all collection caps and 4-byte characters, instead of mock sizes."""
    stamp = '2026-12-17T23:59:58Z'
    events = [{'revision': i, 'at': stamp, 'action': 'baseline-updated'} for i in range(1, 56)]
    events.append({'revision': 56, 'at': stamp, 'action': 'baseline-frozen'})
    changes = []
    for i in range(100):
        rid = f'{100_000 + i:032x}'
        changes.append({'id': rid, 'title': _wide(i, 120), 'reason': _wide(i, 1000), 'status': 'approved',
                        'decidedRevision': 157+i,
                        'items': [{'direction': 'add', **_entry(1000+i*20+j)} for j in range(20)]})
        events.append({'revision': 57+i, 'at': stamp, 'action': 'change-proposed', 'changeId': rid})
    for i, change in enumerate(changes):
        events.append({'revision': 157+i, 'at': stamp, 'action': 'change-approved', 'changeId': change['id']})
    return {'schema': 1, 'revision': 256, 'project': {'name': _wide(1, 100), 'currency': 'EUR'},
            'baseline': {'frozen': True, 'items': [_entry(i) for i in range(1,101)]},
            'changes': changes, 'events': events}


class MaximumBackupCapacity(unittest.TestCase):
    def test_collection_and_utf8_width_caps_fit_one_exact_restore(self):
        workspace = maximum_snapshot()
        encoded = encode_backup(workspace).encode('utf-8')
        self.assertLess(len(encoded), MAX_BACKUP_BYTES)
        self.assertGreater(len(encoded), 1_500_000)
        self.assertEqual(decode_backup(encoded, validate_state), workspace)
        self.assertEqual(encode_backup(decode_backup(encoded, validate_state)).encode('utf-8'), encoded)
        summary = summarize(workspace)
        self.assertEqual(summary['baseline'], '100000000000000.00')
        self.assertEqual(summary['total'], '2100000000000000.00')
        self.assertEqual(len(workspace['events']), 256)
        self.assertEqual(len(workspace['changes']), 100)
        self.assertEqual(sum(len(c['items']) for c in workspace['changes']), 2000)


if __name__ == '__main__':
    unittest.main()
