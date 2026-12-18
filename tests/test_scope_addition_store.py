"""Schema-transition coverage for exact removal of earlier approved added work."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scope_disk import DiskError
from scope_export import encode_backup
from scope_math import ScopeError
from scope_store import Rejected, ScopeStore, validate_state


BASE = {"label": "Смета для мастерской", "unit": "hour", "quantity": "1", "rate": "10"}
ADDED = {"label": "Дополнительная иллюстрация", "unit": "hour", "quantity": "1", "rate": "0.01", "direction":"add"}


class RemovalOfApprovedWork(unittest.TestCase):
    def setUp(self):
        book = tempfile.TemporaryDirectory(prefix="scope-approved-removal-")
        self.addCleanup(book.cleanup)
        self.path = Path(book.name) / "Вымышленная смета.json"

    def frozen(self, store):
        store.put_baseline(0, "Демо работы", "RUB", [BASE])
        return store.freeze(1)

    def accepted_origin(self, store):
        self.frozen(store)
        drafted = store.propose(2, "Добавили работу", "Вымышленное согласование.", [ADDED])
        origin = drafted["changes"][0]
        approved = store.decide(3, origin["id"], "approved")
        return approved, origin["items"][0]["id"]

    @staticmethod
    def remove(ident, quantity):
        return [{"direction":"remove", "addedItemId":ident, "quantity":quantity}]

    def test_existing_v1_state_reopens_unchanged_until_first_schema2_proposal_commits(self):
        with ScopeStore(self.path) as store:
            old, ident = self.accepted_origin(store)
            self.assertEqual(old["schema"], 1)
            raw = self.path.read_bytes(), self.path.stat().st_mtime_ns
            self.assertEqual(validate_state(json.loads(raw[0]))["schema"], 1)
        with ScopeStore(self.path) as reopened:
            self.assertEqual(reopened.get(), old)
            self.assertEqual((self.path.read_bytes(),self.path.stat().st_mtime_ns), raw)
            self.assertEqual(reopened.backup().encode(), raw[0])
            self.assertEqual(old["summary"]["removableAdditions"], {ident:"1.00"})
            with patch("scope_disk.os.replace", side_effect=OSError("test I/O failure")):
                with self.assertRaises(DiskError):
                    reopened.propose(4, "Снять половину", "Отдельный запрос.", self.remove(ident,"0.50"))
            self.assertEqual(reopened.get(), old)
            self.assertEqual((self.path.read_bytes(),self.path.stat().st_mtime_ns), raw)
            extended = reopened.propose(4, "Снять половину", "Отдельный запрос.", self.remove(ident,"0.50"))
            self.assertEqual((extended["schema"],extended["revision"]), (2,5))
            self.assertEqual((extended["baseline"],extended["changes"][0]), (old["baseline"],old["changes"][0]))
            self.assertEqual(extended["events"][:4], old["events"])
            self.assertEqual(extended["summary"]["total"], "10.01")
            self.assertEqual(extended["summary"]["removableAdditions"][ident], "1.00")
            raw = self.path.read_bytes(), self.path.stat().st_mtime_ns
        with ScopeStore(self.path) as reopened:
            self.assertEqual(reopened.get(), extended)
            self.assertEqual((self.path.read_bytes(),self.path.stat().st_mtime_ns), raw)
            self.assertEqual(reopened.backup().encode(), raw[0])

    def test_invalid_addition_refs_and_duplicate_or_oversize_remove_are_write_free(self):
        with ScopeStore(self.path) as store:
            frozen = self.frozen(store)
            base_id = frozen["baseline"]["items"][0]["id"]
            planned = store.propose(2, "Запланировали", "Ещё не одобрено.", [ADDED])
            origin = planned["changes"][0]
            ident = origin["items"][0]["id"]
            raw = self.path.read_bytes()
            with self.assertRaises(ScopeError):
                store.propose(3, "Не снимать предложение", "Вымышленная проверка.", self.remove(ident,"1"))
            self.assertEqual(self.path.read_bytes(), raw)
            declined = store.decide(3, origin["id"], "rejected")
            raw = self.path.read_bytes()
            with self.assertRaises(ScopeError):
                store.propose(4, "Не снимать отказ", "Вымышленная проверка.", self.remove(ident,"1"))
            self.assertEqual(store.get(), declined)
            self.assertEqual(self.path.read_bytes(), raw)
            another = store.propose(4, "Другой объём", "Вымышленный новый вариант.", [ADDED])
            c = another["changes"][-1]
            approved = store.decide(5, c["id"], "approved")
            ident = c["items"][0]["id"]
            raw = self.path.read_bytes()
            bad = [self.remove(base_id,"1"), self.remove("a"*32,"1"),
                   [{"direction":"remove","baselineId":ident,"quantity":"1"}],
                   [{"direction":"remove","baselineId":base_id,"addedItemId":ident,"quantity":"1"}],
                   self.remove(ident,"1.01"), self.remove(ident,"0.50")*2]
            for items in bad:
                with self.subTest(items=items), self.assertRaises(ScopeError):
                    store.propose(6,"Неподходящая ссылка", "Вымышленная проверка.", items)
                self.assertEqual(store.get(), approved)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_residual_replays_chronologically_and_does_not_change_previous_approval(self):
        with ScopeStore(self.path) as store:
            source,ident = self.accepted_origin(store)
            base = source["baseline"]["items"][0]["id"]
            one = store.propose(4,"Первая половина", "Изменение решения о части объёма.", self.remove(ident,"0.50"))["changes"][-1]
            two = store.propose(5,"Вторая половина","Остаток решения тоже меняют.", self.remove(ident,"0.50"))["changes"][-1]
            stale_side = store.propose(6,"Вариант целиком","Другой вариант всё ещё предложен.", self.remove(ident,"1"))["changes"][-1]
            raw = self.path.read_bytes()
            estimate = store.approval_preview(7,one["id"])["preview"]
            self.assertEqual((estimate["currentTotal"],estimate["nextTotal"],estimate["changeAmount"]), ("10.01","10.01","0.00"))
            self.assertEqual((estimate["removable"][base],estimate["removableAdditions"][ident]), ("1.00","0.50"))
            self.assertEqual(self.path.read_bytes(),raw)
            first = store.decide(7,one["id"],"approved")
            composition = store.current_scope(8)["composition"]
            addition = next(r for r in composition["items"] if r["id"]==ident)
            self.assertEqual((addition["quantity"],addition["amount"]), ("0.50","0.01"))
            self.assertEqual(first["changes"][0],source["changes"][0])
            raw=self.path.read_bytes()
            with self.assertRaises(Rejected) as refused:
                store.approval_preview(8,stale_side["id"])
            self.assertEqual(refused.exception.code,"overdraw")
            self.assertEqual(self.path.read_bytes(),raw)
            end = store.decide(8,two["id"],"approved")
            self.assertEqual((end["summary"]["total"],end["summary"]["removableAdditions"][ident]), ("10.00","0.00"))
            self.assertEqual(end["summary"]["byChange"][source["changes"][0]["id"]],"0.01")
            self.assertEqual(end["summary"]["byChange"][two["id"]],"-0.01")
            self.assertNotIn(ident,{r["id"] for r in store.current_scope(9)["composition"]["items"]})
            historic = store.compare_versions(9,4,9)["comparison"]
            self.assertEqual((historic["from"]["total"],historic["to"]["total"],historic["delta"]),("10.01","10.00","-0.01"))
            report = store.report()
            self.assertEqual(report.count("| Убрать | Дополнительная иллюстрация |"),3)
            self.assertIn("| Добавить | Дополнительная иллюстрация |",report)
            self.assertIn("Изменение сметы: -0.01 RUB.",report)
        with ScopeStore(self.path) as reopened:
            self.assertEqual(reopened.get(),end)

    def test_backup_cannot_point_to_an_origin_approved_after_dependent_proposal(self):
        with ScopeStore(self.path) as store:
            _, ident = self.accepted_origin(store)
            store.propose(4,"Снимали часть","Синтетический запрос.",self.remove(ident,"0.50"))
        good=self.path.read_bytes()
        candidate=json.loads(good)
        self.assertEqual(validate_state(candidate)["schema"],2)
        candidate["schema"]=1
        with self.assertRaises(ScopeError):
            validate_state(candidate)
        candidate["schema"]=2
        candidate["changes"][0]["decidedRevision"]=5
        raw_events=candidate["events"]
        raw_events[3],raw_events[4]=(raw_events[4]|{"revision":4},raw_events[3]|{"revision":5})
        damaged=encode_backup(candidate).encode()
        self.path.write_bytes(damaged)
        with self.assertRaisesRegex(ScopeError,"не была одобрена"):
            validate_state(candidate)
        with self.assertRaises(DiskError):
            ScopeStore(self.path)
        self.assertEqual(self.path.read_bytes(),damaged)
        self.path.write_bytes(good)
        with ScopeStore(self.path) as recovered:
            self.assertEqual(recovered.get()["revision"],5)


if __name__=="__main__":
    unittest.main()
