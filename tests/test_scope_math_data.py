"""Independent examples and stdlib decimal oracle for Scope Ledger."""

import random
import unittest
from decimal import Decimal, ROUND_HALF_UP

from scope_math import ScopeError, format_fixed, parse_fixed, removal_credit, round_product


class FixedPrimitives(unittest.TestCase):
    def test_comma_dot_leading_zeros_and_canonical_sign(self):
        def parse(value):
            return parse_fixed(value, field='Количество', minimum=0, maximum=1000000)

        for value, expected in ((' 01,2 ', 120), ('0.01', 1), ('0', 0), ('10', 1000), ('1,10', 110)):
            with self.subTest(value=value):
                self.assertEqual(parse(value), expected)
        self.assertEqual(format_fixed(-110), '-1.10')
        self.assertEqual(format_fixed(0), '0.00')
        self.assertEqual(format_fixed(12345), '123.45')

    def test_ingress_rejects_noncanonical_notation_without_guessing(self):
        values = (0, 0.1, True, None, ['1'], ' NaN ', '+1', '-0.00', '1e3', '.1', '1.',
                  '1,', '1.001', '1.2,3', '1 234', '1\u202f234', '1_000', '١', '\x001', '0'*33)
        for value in values:
            with self.subTest(value=value):
                with self.assertRaises(ScopeError):
                    parse_fixed(value, field='Ставка', minimum=0, maximum=100000)

    def test_range_enforces_lowest_unit_and_upper_bound(self):
        for value in ('0', '9999.99'):
            with self.subTest(value=value):
                with self.assertRaises(ScopeError):
                    parse_fixed(value, field='Количество', minimum=1, maximum=1000)
        self.assertEqual(parse_fixed('0.01', field='Количество', minimum=1, maximum=1000), 1)
        self.assertEqual(parse_fixed('10.00', field='Количество', minimum=1, maximum=1000), 1000)

    def test_credit_conserves_each_cent_across_multiple_fractional_decisions(self):
        self.assertEqual(round_product(50, 1), 1)
        self.assertEqual(removal_credit(100, 1, 0, 50), 0)
        self.assertEqual(removal_credit(100, 1, 50, 50), 1)
        rng = random.Random(58191)
        for _ in range(500):
            original_quantity = rng.randint(2, 100000)
            rate = rng.randint(0, 10000000)
            parts = sorted(set((0, original_quantity) + tuple(rng.randint(1, original_quantity - 1) for _ in range(5))))
            parts = [hi - lo for lo, hi in zip(parts, parts[1:])]
            rng.shuffle(parts)
            consumed = credited = 0
            for quantity in parts:
                credit = removal_credit(original_quantity, rate, consumed, quantity)
                self.assertGreaterEqual(credit, 0)
                consumed += quantity
                credited += credit
                remaining_subtotal = (Decimal(original_quantity-consumed) * Decimal(rate) / Decimal(100)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
                self.assertEqual(credited + int(remaining_subtotal), round_product(original_quantity, rate))

    def test_invalid_removal_does_not_produce_an_estimate(self):
        for before, now in ((0, 0), (80, 21), (-1, 5), (0, -1), (100, 1)):
            with self.subTest(before=before, now=now):
                with self.assertRaises(ScopeError):
                    removal_credit(100, 200, before, now)

    def test_rounding_oracle_across_half_boundaries(self):
        p = random.Random(29012)
        pairs = [(quantity, rate) for quantity in range(-151, 152) for rate in (1, 49, 50, 51, 99, 100, 101)]
        pairs += [(p.randint(-10000000, 10000000), p.randint(0, 99999999)) for _ in range(500)]
        for quantity, rate in pairs:
            expected = (Decimal(quantity) * Decimal(rate) / Decimal(100)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
            self.assertEqual(round_product(quantity, rate), int(expected), (quantity, rate))


if __name__ == '__main__':
    unittest.main()
