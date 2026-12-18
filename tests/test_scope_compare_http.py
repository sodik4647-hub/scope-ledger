"""Actual local comparison of frozen estimates and previously approved scopes."""

from datetime import datetime
import unittest

from scope_qa_support import ScopeCase
from test_scope_http import BASELINE, CHANGE

COMPARE="/api/history/compare"
MARKUP="Сохраняемая причина, не часть сверки."


def seed(case):
    case.apply("PUT","/api/baseline",BASELINE)
    frozen=case.apply("POST","/api/freeze")
    base=frozen["baseline"]["items"][0]
    one=case.apply("POST","/api/changes",CHANGE | {"reason":MARKUP})["changes"][-1]
    pending=case.apply("POST","/api/changes",CHANGE | {"title":"Не принято, отдельная версия"})["changes"][-1]
    two=case.apply("POST","/api/changes",CHANGE | {"title":"Часть согласованного часа снята",
                 "reason":MARKUP,"items":[{"direction":"remove","baselineId":base["id"],"quantity":"0.75"}]})["changes"][-1]
    first=case.apply("POST","/api/decision",{"id":one["id"],"status":"approved"})
    rejected=case.apply("POST","/api/decision",{"id":pending["id"],"status":"rejected"})
    latest=case.apply("POST","/api/decision",{"id":two["id"],"status":"approved"})
    return frozen,first,rejected,latest,one,two


class ScopeComparisonAcceptance(ScopeCase):
    def compare(self,a,b,*,status=200,revision=None):
        return self.apply("POST",COMPARE,{"fromRevision":a,"toRevision":b},status=status,revision=revision)

    def test_real_frozen_to_current_and_single_approved_delta_are_read_only(self):
        frozen,first,rejected,latest,one,two=seed(self)
        a=frozen["revision"]; b=first["revision"]; z=latest["revision"]
        disk=self.app.checkpoint()
        wide=self.compare(a,z)["comparison"]
        self.assertEqual((wide["currency"],wide["baseline"],wide["from"]["total"],wide["to"]["total"],wide["delta"]),
                         ("RUB","155.62","155.62","90.85","-64.77"))
        self.assertEqual([(v["id"],v["decidedRevision"],v["amount"]) for v in wide["added"]],
                         [(one["id"],b,"10.61"),(two["id"],z,"-75.38")])
        self.assertEqual((wide["from"]["approvedCount"],wide["to"]["approvedCount"]),(0,2))
        self.assertNotIn(MARKUP,str(wide))
        self.assertNotIn("Не принято",str(wide))
        for edge in ("from","to"):
            self.assertEqual(datetime.fromisoformat(wide[edge]["at"].replace("Z","+00:00")).utcoffset().total_seconds(),0)
        precise=self.compare(b,z)["comparison"]
        self.assertEqual((precise["from"]["total"],precise["to"]["total"],precise["delta"]),
                         ("166.23","90.85","-75.38"))
        self.assertEqual([item["id"] for item in precise["added"]],[two["id"]])
        self.assertEqual(self.state(),latest)
        self.assertEqual(self.app.checkpoint(),disk)
        self.app.stop(); self.app.start()
        self.assertEqual(self.compare(a,z)["comparison"],wide)
        self.assertEqual(self.app.checkpoint(),disk)

    def test_unsettled_choices_stale_revision_inversion_and_same_cutoff(self):
        frozen,first,rejected,latest,_,_=seed(self)
        b=first["revision"]; z=latest["revision"]
        saved=self.app.checkpoint()
        for left,right,status in ((1,z,409),(b,rejected["revision"],409),(z,b,400),(str(b),z,400)):
            self.assertIn("message",self.compare(left,right,status=status))
        self.assertEqual(self.compare(b,z,revision=rejected["revision"],status=409)["error"],"stale")
        same=self.compare(z,z)["comparison"]
        self.assertEqual(same["delta"],"0.00")
        self.assertEqual(same["from"],same["to"])
        self.assertEqual(same["added"],[])
        self.assertEqual(self.state(),latest)
        self.assertEqual(self.app.checkpoint(),saved)


if __name__=="__main__":
    unittest.main()
