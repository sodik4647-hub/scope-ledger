"""Acceptance against the actual Scope Ledger CLI and HTTP interface."""

import json
import subprocess
import sys
import unittest

from scope_qa_support import ManagedScope, ROOT, ScopeCase


BASELINE = {
    "name": "Учебный сайт «Пекарня»",
    "currency": "RUB",
    "items": [
        {"label":"Подготовка страницы","unit":"hour","quantity":"1.25","rate":"100.50"},
        {"label":"Адаптация формы","unit":"hour","quantity":"1,5","rate":"19.99"},
    ],
}
CHANGE = {
    "title":"Добавить категорию",
    "reason":"Учебное изменение после согласования.",
    "items":[{"label":"Категория меню","unit":"hour","quantity":"1.01","rate":"10.50","direction":"add"}],
}


class ScopeEditorialAcceptance(ScopeCase):
    def save(self, body=None, **kwargs):
        return self.apply("PUT","/api/baseline",BASELINE if body is None else body,**kwargs)

    def agree(self):
        self.save()
        return self.apply("POST","/api/freeze")

    def change(self, **changes):
        self.apply("POST","/api/changes",CHANGE | changes)
        return self.state()["changes"][-1]

    def decide(self, item, decision, **options):
        return self.apply("POST","/api/decision",{"id":item["id"],"status":decision},**options)

    def test_first_read_does_not_create_plan_or_open_any_external_assets(self):
        state=self.state()
        self.assertEqual(state["revision"],0)
        self.assertFalse(state["baseline"]["frozen"])
        self.assertEqual(state["baseline"]["items"],[])
        self.assertEqual(state["changes"],[])
        self.assertIsNone(self.app.checkpoint())
        http, headers, body=self.app.request("GET","/")
        self.assertEqual(http,200)
        self.assertIn("no-store",headers["cache-control"])
        self.assertIn("connect-src 'self'",headers["content-security-policy"])
        self.assertEqual(headers["x-content-type-options"],"nosniff")
        self.assertNotRegex(body,rb'(?:src|href)=["\']https?://')
        self.assertIsNone(self.app.checkpoint())

    def test_baseline_exact_fixture_fields_and_restart_without_rewriting(self):
        self.save()
        current=self.state()
        self.assertEqual(current["project"],{"name":BASELINE["name"],"currency":"RUB"})
        lines=current["baseline"]["items"]
        self.assertEqual(len({x["id"] for x in lines}),2)
        self.assertEqual([(r["label"],r["unit"],r["quantity"],r["rate"]) for r in lines],
                         [("Подготовка страницы","hour","1.25","100.50"),("Адаптация формы","hour","1.50","19.99")])
        self.assertEqual(current["summary"]["baseline"],"155.62")
        saved=self.app.checkpoint()
        self.assertIsNotNone(saved)
        self.app.stop()
        self.app.start()
        self.assertEqual(self.state(),current)
        self.assertEqual(self.app.checkpoint(),saved)

    def test_draft_cannot_add_change_and_frozen_baseline_cannot_be_edited(self):
        self.save()
        draft=self.state(); raw=self.app.checkpoint()
        self.apply("POST","/api/changes",CHANGE,status=409)
        self.assertEqual(self.state(),draft)
        self.assertEqual(self.app.checkpoint(),raw)
        self.apply("POST","/api/freeze")
        frozen=self.state(); locked=self.app.checkpoint()
        self.assertTrue(frozen["baseline"]["frozen"])
        self.assertEqual(frozen["baseline"]["items"],draft["baseline"]["items"])
        self.save(BASELINE | {"name":"Новая вывеска"},status=409)
        self.assertEqual(self.state(),frozen)
        self.assertEqual(self.app.checkpoint(),locked)

    def test_stale_request_holds_draft_revision_and_rejects_duplicate_pending_retry(self):
        self.agree()
        original=self.state()
        self.apply("POST","/api/changes",CHANGE,revision=original["revision"])
        stored=self.state(); raw=self.app.checkpoint()
        self.apply("POST","/api/changes",CHANGE,revision=original["revision"],status=409)
        self.assertEqual(self.state(),stored)
        self.assertEqual(self.app.checkpoint(),raw)
        self.apply("POST","/api/changes",CHANGE,status=409)
        self.assertEqual(self.state(),stored)
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(len(stored["changes"]),1)
        self.assertEqual(stored["changes"][0]["status"],"proposed")

    def test_proposed_approved_and_rejected_are_two_distinct_final_decisions(self):
        self.agree(); agreed=self.state()
        approved=self.change()
        pending=self.change(title="Другой десерт",reason="Пока не согласован.")
        rejected=self.change(title="Позднее меню",reason="Сохранить причину для истории.")
        self.assertEqual(len({x["id"] for x in [approved,pending,rejected]}),3)
        self.decide(approved,"approved")
        self.decide(rejected,"rejected")
        settled=self.state(); raw=self.app.checkpoint()
        by_id={x["id"]:x for x in settled["changes"]}
        self.assertEqual(by_id[approved["id"]]["status"],"approved")
        self.assertEqual(by_id[pending["id"]]["status"],"proposed")
        self.assertEqual(by_id[rejected["id"]]["status"],"rejected")
        self.assertEqual(settled["baseline"],agreed["baseline"])
        self.assertEqual({k:settled["summary"][k] for k in ("baseline","approved","pending","rejected","total")},
                         {"baseline":"155.62","approved":"10.61","pending":"10.61","rejected":"10.61","total":"166.23"})
        revisions=[e["revision"] for e in settled["events"]]
        self.assertEqual(revisions,sorted(set(revisions)))
        for item in (approved,rejected):
            verdict_revisions={e["revision"] for e in settled["events"] if e.get("changeId")==item["id"]}
            self.assertIn(by_id[item["id"]]["decidedRevision"],verdict_revisions)
        self.decide(approved,"rejected",status=409)
        self.decide(rejected,"approved",status=409)
        self.assertEqual(self.state(),settled)
        self.assertEqual(self.app.checkpoint(),raw)

    def test_malformed_money_and_empty_reason_refuse_atomic_save(self):
        self.agree(); before=self.state(); raw=self.app.checkpoint()
        for invalid_rate in ("-1.00","12.345",1.25):
            with self.subTest(rate=invalid_rate):
                self.apply("POST","/api/changes",{**CHANGE,"items":[{**CHANGE["items"][0],"rate":invalid_rate}]},status=400)
        self.apply("POST","/api/changes",CHANGE | {"reason":""},status=400)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),raw)

    def test_partial_removals_use_original_rate_and_cannot_generate_a_phantom_cent(self):
        self.save(BASELINE | {"items":[{"label":"Час консультации","unit":"hour","quantity":"1","rate":"0.01"}]})
        self.apply("POST","/api/freeze")
        agreed=self.state()
        reference=agreed["baseline"]["items"][0]
        rows=[{"direction":"remove","baselineId":reference["id"],"quantity":"0.50"}]
        first=self.change(title="Первая половина",items=rows)
        second=self.change(title="Оставшаяся половина",items=rows)
        proposed=self.state()
        self.assertEqual(proposed["summary"]["pending"],"-0.02")
        self.decide(first,"approved")
        midway=self.state()
        self.assertEqual(midway["summary"]["byChange"][first["id"]],"0.00")
        self.assertEqual(midway["summary"]["removable"][reference["id"]],"0.50")
        self.assertEqual(midway["summary"]["total"],"0.01")
        self.decide(second,"approved")
        done=self.state()
        self.assertEqual(done["summary"]["byChange"][second["id"]],"-0.01")
        self.assertEqual(done["summary"]["approved"],"-0.01")
        self.assertEqual(done["summary"]["removable"][reference["id"]],"0.00")
        self.assertEqual(done["summary"]["total"],"0.00")
        self.assertEqual(done["baseline"],agreed["baseline"])
        saved=self.app.checkpoint()
        self.app.stop(); self.app.start()
        self.assertEqual(self.state(),done)
        self.assertEqual(self.app.checkpoint(),saved)

    def test_overdrawn_approval_never_removes_more_hours_than_the_agreed_scope(self):
        self.agree(); base=self.state()["baseline"]["items"][0]
        def removal(qty): return [{"direction":"remove","baselineId":base["id"],"quantity":qty}]
        first=self.change(title="Отложить часть работы",items=removal("0.75"))
        second=self.change(title="Уменьшить ещё",items=removal("1.00"))
        self.decide(first,"approved")
        before=self.state(); raw=self.app.checkpoint()
        rejected=self.decide(second,"approved",status=409)
        self.assertIn("message",rejected)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(before["summary"]["removable"][base["id"]],"0.50")
        self.decide(second,"rejected")
        self.assertEqual(self.state()["summary"]["total"],before["summary"]["total"])

    def test_markdown_and_backup_are_downloads_without_updates(self):
        self.agree()
        event=self.change()
        self.decide(event,"approved")
        before=self.state(); raw=self.app.checkpoint()
        code, headers, markdown=self.app.request("GET","/api/export.md")
        self.assertEqual(code,200)
        self.assertIn("text/markdown",headers["content-type"])
        self.assertIn("attachment",headers["content-disposition"])
        md=markdown.decode("utf-8-sig")
        for value in (BASELINE["name"],CHANGE["title"],CHANGE["items"][0]["label"]):
            self.assertIn(value,md)
        self.assertRegex(md,r"(?i)(не.{0,20}(договор|сч[её]т)|не.{0,40}подпис)")
        code, headers, snapshot=self.app.request("GET","/api/backup")
        self.assertEqual(code,200)
        self.assertIn("application/json",headers["content-type"])
        self.assertIn("attachment",headers["content-disposition"])
        copy=json.loads(snapshot)
        self.assertEqual(copy["revision"],before["revision"])
        for field in ("project","baseline","changes"):
            self.assertEqual(copy[field],before[field])
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(self.state(),before)

    def test_operator_inspects_and_restores_backup_only_into_new_path(self):
        self.agree()
        change=self.change()
        self.decide(change,"approved")
        before=self.state(); raw=self.app.checkpoint()
        backup=self.scratch/"Безопасная копия.json"
        backup.write_bytes(self.app.request("GET","/api/backup")[2])
        copied=self.scratch/"Копия для отдельного запуска.json"
        def cli(*args):
            return subprocess.run([sys.executable,"-B",str(ROOT/"server.py"),*map(str,args)],
                                  cwd=self.scratch,capture_output=True,text=True,encoding="utf-8",timeout=8)
        inspected=cli("inspect-backup",backup)
        self.assertEqual(inspected.returncode,0,(inspected.stdout,inspected.stderr))
        metadata=json.loads(inspected.stdout)
        self.assertTrue(metadata["frozen"])
        self.assertEqual(metadata["baselineCount"],2)
        self.assertEqual(metadata["changesCount"],1)
        self.assertEqual(metadata["summary"]["total"],"166.23")
        self.assertNotIn(BASELINE["name"],inspected.stdout)
        self.assertNotIn(CHANGE["reason"],inspected.stdout)
        self.assertFalse(copied.exists())
        self.assertEqual(self.app.checkpoint(),raw)
        blocked=cli("restore-backup",backup,"--db",self.app.data)
        self.assertNotEqual(blocked.returncode,0,(blocked.stdout,blocked.stderr))
        self.assertNotIn("Traceback",blocked.stderr)
        self.assertEqual(self.app.checkpoint(),raw)
        result=cli("restore-backup",backup,"--db",copied)
        self.assertEqual(result.returncode,0,(result.stdout,result.stderr))
        written=copied.read_bytes()
        self.assertNotEqual(cli("restore-backup",backup,"--db",copied).returncode,0)
        self.assertEqual(copied.read_bytes(),written)
        sibling=ManagedScope(self.scratch,copied.name)
        self.addCleanup(sibling.stop)
        sibling.start()
        self.assertEqual(sibling.json_call("GET","/api/state"),(200,before))
        self.assertEqual(self.app.checkpoint(),raw)


if __name__=="__main__":
    unittest.main()
