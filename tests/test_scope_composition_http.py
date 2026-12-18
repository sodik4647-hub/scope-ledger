"""Current approved work is distinct from the private history and pending quotes."""

from decimal import Decimal
import unittest

from scope_qa_support import ScopeCase
from test_scope_http import BASELINE, CHANGE

CURRENT="/api/scope/current"
CENTS="Пробная строка со снятием"
STABLE="Постоянная работа"
APPROVED="Согласованная новая строка"
PENDING="Работа только на рассмотрении"
REJECTED="Отклонённая строка"
PRIVATE_REASON="Учебная внутренняя причина, не выгружать."
BASE=BASELINE | {"items":[
    {"label":CENTS,"unit":"hour","quantity":"1","rate":"0.01"},
    {"label":STABLE,"unit":"fixed","quantity":"1","rate":"10"},
]}


def scenario(case):
    case.apply("PUT","/api/baseline",BASE)
    locked=case.apply("POST","/api/freeze")
    reference=locked["baseline"]["items"][0]
    kept=locked["baseline"]["items"][1]
    remaining={"direction":"remove","baselineId":reference["id"],"quantity":"0.50"}
    a=case.apply("POST","/api/changes",CHANGE | {"title":"Внутренняя первая замена",
          "reason":PRIVATE_REASON,"items":[remaining]})["changes"][-1]
    second=case.apply("POST","/api/changes",CHANGE | {"title":"Внутренняя вторая замена",
          "reason":PRIVATE_REASON,"items":[remaining]})["changes"][-1]
    for label,verdict in ((APPROVED,"approved"),(PENDING,None),(REJECTED,"rejected")):
        prev=case.apply("POST","/api/changes",CHANGE | {"title":"Запись запроса: "+label,"reason":PRIVATE_REASON,
            "items":[{"direction":"add","label":label,"unit":"hour","quantity":"1.25","rate":"9.99"}]})
        if verdict:
            case.apply("POST","/api/decision",{"status":verdict,"id":prev["changes"][-1]["id"]})
    current=case.apply("POST","/api/decision",{"status":"approved","id":a["id"]})
    return current,second,reference,kept


class ScopeCompositionAcceptance(ScopeCase):
    def test_current_projection_and_markdown_reconcile_half_cent_and_exclude_internal_material(self):
        before,second,reference,kept=scenario(self)
        raw=self.app.checkpoint()
        body=self.apply("POST",CURRENT)
        self.assertEqual(body["revision"],before["revision"])
        doc=body["composition"]
        self.assertEqual((doc["currency"],doc["total"],doc["baselineCount"],doc["additionCount"]),("RUB","22.50",2,1))
        rows=doc["items"]
        self.assertEqual([(line["source"],line["label"],line["quantity"],line["rate"],line["amount"]) for line in rows],
                         [("baseline",CENTS,"0.50","0.01","0.01"),
                          ("baseline",STABLE,"1.00","10.00","10.00"),
                          ("approved-addition",APPROVED,"1.25","9.99","12.49")])
        self.assertEqual([row["id"] for row in rows[:2]],[reference["id"],kept["id"]])
        self.assertNotIn(PRIVATE_REASON,str(body))
        self.assertNotIn(PENDING,str(body))
        self.assertNotIn(REJECTED,str(body))
        self.assertEqual(sum(Decimal(row["amount"]) for row in rows),Decimal(doc["total"]))
        self.assertEqual(self.apply("POST",CURRENT,{"format":"json"}),body)
        code,headers,binary=self.app.request("POST",CURRENT,{"revision":before["revision"],"format":"markdown"})
        self.assertEqual(code,200)
        self.assertIn("text/markdown",headers["content-type"])
        self.assertIn('attachment; filename="scope-ledger-current-scope.md"',headers["content-disposition"])
        export=binary.decode("utf-8-sig")
        for present in (CENTS,STABLE,APPROVED):
            self.assertIn(present,export)
        for omitted in (PRIVATE_REASON,PENDING,REJECTED,"Внутренняя первая замена",reference["id"]):
            self.assertNotIn(omitted,export)
        full=self.app.request("GET","/api/export.md")[2].decode("utf-8-sig")
        self.assertIn(PRIVATE_REASON,full)
        self.assertIn(PENDING,full)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),raw)
        final=self.apply("POST","/api/decision",{"status":"approved","id":second["id"]})
        later=self.apply("POST",CURRENT)["composition"]
        self.assertEqual((later["total"],later["baselineCount"],later["additionCount"]),("22.49",1,1))
        self.assertEqual([row["label"] for row in later["items"]],[STABLE,APPROVED])
        self.assertEqual(final["baseline"],before["baseline"])

    def test_readonly_quote_refuses_draft_stale_and_unknown_format_without_implicit_export(self):
        self.apply("PUT","/api/baseline",BASE)
        before=self.state(); saved=self.app.checkpoint()
        for format in ("json","markdown"):
            self.assertEqual(self.apply("POST",CURRENT,{"format":format},status=409)["error"],"not-frozen")
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),saved)
        self.apply("POST","/api/freeze")
        locked=self.state(); raw=self.app.checkpoint()
        self.assertEqual(self.apply("POST",CURRENT,{"format":"markdown"},revision=before["revision"],status=409)["error"],"stale")
        self.assertIn("message",self.apply("POST",CURRENT,{"format":"PDF"},status=400))
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(self.state(),locked)


if __name__=="__main__":
    unittest.main()
