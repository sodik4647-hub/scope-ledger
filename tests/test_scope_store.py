"""Mechanics of atomic local scope decisions and exact history."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from scope_disk import DiskError
from scope_math import ScopeError
from scope_store import Rejected, ScopeStore, validate_state


class ScopeStoreTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="scope-store-cas-")
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "Локальная рабочая смета.json"

    def agree(self, store):
        prepared = store.put_baseline(0, "Демо сайта", "RUB",
                                      [{"label": "Работа редактора", "unit": "hour", "quantity": "1", "rate": "0,01"}])
        fixed = store.freeze(1)
        self.assertEqual(prepared["baseline"]["items"], fixed["baseline"]["items"])
        return fixed["baseline"]["items"][0]["id"]

    @staticmethod
    def reduction(base_id, qty="0.50"):
        return [{"direction": "remove", "baselineId": base_id, "quantity": qty}]

    def test_exact_half_cent_approval_preview_is_readonly_and_commit_guarded(self):
        with ScopeStore(self.path) as store:
            base = self.agree(store)
            first = store.propose(2, "Снять первую половину", "Часть уже готова.", self.reduction(base))
            second = store.propose(3, "Снять вторую половину", "Остальное согласовано отдельно.", self.reduction(base))
            first_id = first["changes"][0]["id"]
            second_id = second["changes"][1]["id"]
            disk = self.path.read_bytes()
            peek = store.approval_preview(4, first_id)["preview"]
            self.assertEqual((peek["changeAmount"], peek["currentTotal"], peek["nextTotal"]), ("0.00", "0.01", "0.01"))
            self.assertEqual(peek["removable"][base], "0.50")
            self.assertEqual(self.path.read_bytes(), disk)
            with patch("scope_disk.os.replace", side_effect=OSError("test I/O failure")):
                with self.assertRaises(DiskError):
                    store.decide(4, first_id, "approved")
            self.assertEqual(self.path.read_bytes(), disk)
            self.assertEqual(store.get(), second)

            store.decide(4, first_id, "approved")
            after = store.approval_preview(5, second_id)["preview"]
            self.assertEqual((after["changeAmount"], after["nextTotal"], after["removable"][base]), ("-0.01", "0.00", "0.00"))
            end = store.decide(5, second_id, "approved")
            self.assertEqual(end["summary"]["total"], "0.00")
            self.assertEqual(end["summary"]["byChange"][second_id], "-0.01")
            self.assertEqual(end["baseline"], second["baseline"])
        with ScopeStore(self.path) as restored:
            self.assertEqual(restored.get(), end)

    def test_two_competing_approvals_do_not_overdraw_after_refresh(self):
        with ScopeStore(self.path) as store:
            base = self.agree(store)
            first = store.propose(2, "Первый вариант", "Первый порядок работ.", self.reduction(base, "1"))
            second = store.propose(3, "Второй вариант", "Другой порядок работ.", self.reduction(base, "1"))
            ids = [first["changes"][0]["id"], second["changes"][1]["id"]]
            barrier = Barrier(2, timeout=5)

            def approve(ident):
                barrier.wait()
                try:
                    store.decide(4, ident, "approved")
                except Rejected as exc:
                    self.assertEqual(exc.code, "stale")
                    return ident
                return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(approve, ids))
            loser = [ident for ident in results if ident is not None]
            self.assertEqual(len(loser), 1)
            saved = store.get()
            disk = self.path.read_bytes()
            self.assertEqual(saved["revision"], 5)
            self.assertEqual(saved["summary"]["removable"][base], "0.00")
            with self.assertRaises(Rejected) as refused:
                store.approval_preview(5, loser[0])
            self.assertEqual(refused.exception.code, "overdraw")
            with self.assertRaises(Rejected):
                store.decide(5, loser[0], "approved")
            self.assertEqual(store.get(), saved)
            self.assertEqual(self.path.read_bytes(), disk)

    def test_missing_audit_record_stops_restore_without_modifying_corrupted_json(self):
        with ScopeStore(self.path) as store:
            base = self.agree(store)
            proposed = store.propose(2, "Пересмотреть объём", "Только учебная работа.", self.reduction(base))
            store.decide(3, proposed["changes"][0]["id"], "approved")
            known = self.path.read_bytes()
        damaged = json.loads(known)
        damaged["events"].pop()
        original = json.dumps(damaged).encode("utf-8")
        self.path.write_bytes(original)
        with self.assertRaises(ScopeError):
            validate_state(damaged)
        with self.assertRaises(DiskError):
            ScopeStore(self.path)
        self.assertEqual(self.path.read_bytes(), original)
        self.path.write_bytes(known)
        with ScopeStore(self.path) as recovered:
            self.assertEqual(recovered.get()["revision"], 4)

    def test_retained_version_compare_uses_exact_approval_order_without_writing(self):
        with ScopeStore(self.path) as store:
            base = self.agree(store)
            first = store.propose(2, "Первая половина часа", "Сокращение первую часть.", self.reduction(base))
            second = store.propose(3, "Вторая половина часа", "Сокращение вторую часть.", self.reduction(base))
            store.decide(4, first["changes"][0]["id"], "approved")
            saved = store.decide(5, second["changes"][1]["id"], "approved")
            disk = self.path.read_bytes()
            compared = store.compare_versions(6, 5, 6)["comparison"]
            self.assertEqual((compared["from"]["total"], compared["to"]["total"], compared["delta"]),
                             ("0.01", "0.00", "-0.01"))
            self.assertEqual(compared["from"]["approvedCount"], 1)
            self.assertEqual(compared["to"]["approvedCount"], 2)
            self.assertEqual(compared["added"][0]["amount"], "-0.01")
            with self.assertRaises(Rejected) as refused:
                store.compare_versions(6, 3, 6)
            self.assertEqual(refused.exception.code, "history-unavailable")
            self.assertEqual(store.get(), saved)
            self.assertEqual(self.path.read_bytes(), disk)

    def test_current_scope_omits_all_unapproved_details_and_matches_exact_remaining_cents(self):
        with ScopeStore(self.path) as store:
            base = self.agree(store)
            partial = store.propose(2, "Снять половину", "Только внутренняя причина частичного снятия.", self.reduction(base))
            approved = store.decide(3, partial["changes"][0]["id"], "approved")
            saved = store.propose(4, "Закрытая идея клиента", "Приватная причина последующего изменения.",
                                  [{"direction":"add","label":"Неподтверждённая строка","unit":"item","quantity":"1","rate":"100"}])
            prior = self.path.read_bytes()
            current = store.current_scope(5)["composition"]
            self.assertEqual(current["total"], approved["summary"]["total"])
            self.assertEqual((current["baselineCount"],current["additionCount"]), (1,0))
            self.assertEqual((current["items"][0]["quantity"],current["items"][0]["amount"]), ("0.50","0.01"))
            markdown = store.current_scope(5, markdown=True)
            self.assertIn("Работа редактора", markdown)
            self.assertNotIn("Неподтверждённая", markdown)
            self.assertNotIn("Приватная причина", markdown)
            self.assertNotIn(base, markdown)
            self.assertEqual(self.path.read_bytes(), prior)
            self.assertEqual(store.get(), saved)


if __name__ == "__main__":
    unittest.main()
