"""Authoritative local read-only preview of approving one proposed scope change."""

import unittest

from scope_qa_support import ScopeCase
from test_scope_http import BASELINE, CHANGE

PREVIEW="/api/decision/preview"
DECIDE="/api/decision"
CENTS_BASE={"label":"Объём мелкой правки","unit":"hour","quantity":"1","rate":"0.01"}


class ScopeDecisionPreview(ScopeCase):
    def setup_negotiation(self,unit=CENTS_BASE):
        self.apply("PUT","/api/baseline",BASELINE | {"items":[unit]})
        self.apply("POST","/api/freeze")
        return self.state()["baseline"]["items"][0]

    def remove(self,label,base,quantity):
        self.apply("POST","/api/changes",CHANGE | {"title":label,"items":[
            {"direction":"remove","baselineId":base["id"],"quantity":quantity}
        ]})
        return self.state()["changes"][-1]

    def preview(self,item,status=200,revision=None):
        return self.apply("POST",PREVIEW,{"id":item["id"]},revision=revision,status=status)

    def approve(self,item):
        return self.apply("POST",DECIDE,{"id":item["id"],"status":"approved"})

    def test_preview_uses_exact_rounding_as_future_approval_and_preserves_every_byte(self):
        original=self.setup_negotiation()
        first=self.remove("Первая доля",original,"0.50")
        second=self.remove("Вторая доля",original,"0.50")
        before=self.state(); raw=self.app.checkpoint()
        preview=self.preview(first)
        self.assertEqual(preview,{"revision":before["revision"],"preview":{
            "id":first["id"],"changeAmount":"0.00","currentTotal":"0.01","nextTotal":"0.01",
            "removable":{original["id"]:"0.50"},"removableAdditions":{},"items":{first["items"][0]["id"]:"0.00"},
        }})
        self.assertEqual(self.preview(first),preview)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.app.checkpoint(),raw)
        approved=self.approve(first)
        self.assertEqual(approved["summary"]["total"],preview["preview"]["nextTotal"])
        self.assertEqual(approved["summary"]["byChange"][first["id"]],preview["preview"]["changeAmount"])
        settled=self.app.checkpoint()
        follow=self.preview(second)
        self.assertEqual(follow["preview"]["changeAmount"],"-0.01")
        self.assertEqual(follow["preview"]["nextTotal"],"0.00")
        self.assertEqual(follow["preview"]["removable"][original["id"]],"0.00")
        self.assertEqual(self.app.checkpoint(),settled)
        actual=self.approve(second)
        self.assertEqual(actual["summary"]["total"],follow["preview"]["nextTotal"])
        self.assertEqual(actual["baseline"],before["baseline"])

    def test_stale_overdraw_or_terminal_requests_never_modify_credit_or_decisions(self):
        unit={**CENTS_BASE,"quantity":"2.00","rate":"19.99"}
        original=self.setup_negotiation(unit)
        first=self.remove("Убрать час",original,"1.00")
        second=self.remove("Превышение остатка",original,"1.25")
        v=self.state()["revision"]
        self.assertEqual(self.preview(second)["preview"]["changeAmount"],"-24.99")
        self.approve(first)
        recorded=self.state(); raw=self.app.checkpoint()
        for case in (self.preview(second,status=409,revision=v),self.preview(second,status=409),
                     self.preview(first,status=409),self.apply("POST",PREVIEW,{"id":"несуществующая заявка"},status=400)):
            self.assertIsInstance(case["message"],str)
        self.assertEqual(self.state(),recorded)
        self.assertEqual(self.app.checkpoint(),raw)
        self.assertEqual(recorded["summary"]["removable"][original["id"]],"1.00")


if __name__=="__main__":
    unittest.main()
