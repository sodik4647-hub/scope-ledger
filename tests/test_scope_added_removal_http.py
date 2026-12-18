"""V6 removal of previously approved additions with explicit historical semantics."""
import json
import subprocess
import sys
import unittest

from scope_qa_support import ManagedScope, ROOT, ScopeCase
from test_scope_http import BASELINE, CHANGE

ADDED="Одобренная часть мелкой правки"
ADD={"direction":"add","label":ADDED,"unit":"hour","quantity":"0.03","rate":"0.50"}


def setup_scope(case):
    case.apply("PUT","/api/baseline",BASELINE)
    return case.apply("POST","/api/freeze")


def addition(case,title="Добавить дробный час",decision="approved"):
    result=case.apply("POST","/api/changes",CHANGE | {"title":title,"items":[ADD]})
    item=result["changes"][-1]
    if decision:
        result=case.apply("POST","/api/decision",{"id":item["id"],"status":decision})
    return result,item,item["items"][0]["id"]


def remove_addition(case,ref,title,qty):
    result=case.apply("POST","/api/changes",CHANGE | {"title":title,
           "items":[{"direction":"remove","addedItemId":ref,"quantity":qty}]})
    return result,result["changes"][-1]


def approve(case,item,**kw):
    return case.apply("POST","/api/decision",{"id":item["id"],"status":"approved"},**kw)


def cli(cwd,*args):
    return subprocess.run([sys.executable,"-B",str(ROOT/"server.py"),*map(str,args)],cwd=cwd,
                          capture_output=True,encoding="utf-8",timeout=10)


class ScopeAddedRemovalAcceptance(ScopeCase):
    def test_repeated_fractional_removals_follow_decision_order_and_do_not_rewrite_prior_history(self):
        base=setup_scope(self); opened,owner,ref=addition(self)
        self.assertEqual((opened["schema"],opened["summary"]["total"],opened["summary"]["removableAdditions"][ref]),(1,"155.64","0.03"))
        pending,one=remove_addition(self,ref,"Первая доля","0.01")
        self.assertEqual((pending["schema"],pending["summary"]["total"]),(2,"155.64"))
        _,two=remove_addition(self,ref,"Вторая доля","0.01")
        all_three,three=remove_addition(self,ref,"Третья доля","0.01")
        self.assertEqual(all_three["summary"]["pending"],"-0.03")
        stamps=[]
        for request,credit,remainder,amount in (
            (two,"-0.01","0.02","155.63"),(one,"0.00","0.01","155.63"),(three,"-0.01","0.00","155.62"),
        ):
            saved=self.app.checkpoint()
            view=self.apply("POST","/api/decision/preview",{"id":request["id"]})["preview"]
            self.assertEqual((view["changeAmount"],view["removableAdditions"][ref],view["nextTotal"],
                              view["items"][request["items"][0]["id"]]),(credit,remainder,amount,credit))
            self.assertEqual(self.app.checkpoint(),saved)
            decision=approve(self,request); stamps.append(decision["revision"])
            self.assertEqual(decision["summary"]["total"],amount)
            scope=self.apply("POST","/api/scope/current")["composition"]
            row=next((r for r in scope["items"] if r["id"]==ref),None)
            if remainder!="0.00":
                self.assertEqual((row["quantity"],row["amount"],row["source"]),(remainder,"0.01","approved-addition"))
            else:
                self.assertIsNone(row)
        self.assertEqual(decision["baseline"],base["baseline"])
        self.assertEqual(decision["changes"][0],opened["changes"][0])
        self.assertEqual([decision["summary"]["byChange"][item["id"]] for item in (owner,two,one,three)],
                         ["0.02","-0.01","0.00","-0.01"])
        historic=self.apply("POST","/api/history/compare",{"fromRevision":opened["revision"],"toRevision":stamps[1]})["comparison"]
        self.assertEqual((historic["from"]["total"],historic["to"]["total"],historic["delta"]),("155.64","155.63","-0.01"))
        self.assertEqual([(r["id"],r["amount"]) for r in historic["added"]],[(two["id"],"-0.01"),(one["id"],"0.00")])
        released=self.app.request("POST","/api/scope/current",{"revision":decision["revision"],"format":"markdown"})[2].decode()
        self.assertNotIn(ADDED,released)
        self.assertIn(ADDED,self.app.request("GET","/api/export.md")[2].decode())

    def test_invalid_sources_and_duplicates_never_promote_v1_or_write(self):
        setup_scope(self)
        _,_,pending=addition(self,"Неодобренная добавка",decision=None)
        _,_,refused=addition(self,"Отклонённая добавка",decision="rejected")
        ready,approved,ref=addition(self,"Доступная добавка")
        original_base=ready["baseline"]["items"][0]["id"]
        original=self.app.checkpoint()
        self.assertNotIn(pending,ready["summary"]["removableAdditions"])
        self.assertNotIn(refused,ready["summary"]["removableAdditions"])
        good={"direction":"remove","addedItemId":ref,"quantity":"0.01"}
        cases=[[good|{"addedItemId":invalid}] for invalid in (pending,refused,original_base,approved["id"])]
        cases.extend([[good|{"quantity":"0.04"}],[good|{"baselineId":original_base}],[good,good]])
        for i,items in enumerate(cases):
            self.apply("POST","/api/changes",CHANGE|{"title":f"Проверка источника {i}","items":items},status=400)
            self.assertEqual(self.state(),ready)
            self.assertEqual(self.app.checkpoint(),original)
        self.assertEqual(self.state()["schema"],1)

    def test_competing_overdraw_survives_restart_and_isolated_copy(self):
        setup_scope(self); _,_,ref=addition(self)
        _,one=remove_addition(self,ref,"Снять первую долю","0.02")
        alternatives,two=remove_addition(self,ref,"Снять ту же долю","0.02")
        self.apply("POST","/api/decision/preview",{"id":two["id"]})
        taken=approve(self,one); raw=self.app.checkpoint()
        self.assertEqual(self.apply("POST","/api/decision/preview",{"id":two["id"]},revision=alternatives["revision"],status=409)["error"],"stale")
        self.assertEqual(self.apply("POST","/api/decision/preview",{"id":two["id"]},status=409)["error"],"overdraw")
        self.assertEqual(approve(self,two,status=409)["error"],"overdraw")
        self.assertEqual(self.state(),taken)
        self.assertEqual(self.app.checkpoint(),raw)
        snapshot=self.scratch/"Отдельная копия V6.json"
        raw_backup=self.app.request("GET","/api/backup")[2]; snapshot.write_bytes(raw_backup)
        copy_path=self.scratch/"Восстановленный план.json"
        restored=cli(self.scratch,"restore-backup",snapshot,"--db",copy_path)
        self.assertEqual(restored.returncode,0,restored.stderr)
        self.assertEqual(copy_path.read_bytes(),raw_backup)
        sibling=ManagedScope(self.scratch,copy_path.name); self.addCleanup(sibling.stop); sibling.start()
        self.assertEqual(sibling.json_call("GET","/api/state"),(200,taken))
        self.app.stop(); self.app.start()
        self.assertEqual((self.state(),self.app.checkpoint()),(taken,raw))
        self.apply("POST","/api/decision",{"id":two["id"],"status":"rejected"})
        self.assertEqual(sibling.json_call("GET","/api/state"),(200,taken))

    def test_v5_packaged_backup_is_exact_and_temporally_invalid_v6_copy_is_refused(self):
        demo=ROOT/"examples/cafe-website-demo-backup.json"; old=demo.read_bytes()
        self.assertEqual(json.loads(old)["schema"],1)
        destination=self.scratch/"Прежний план V5.json"
        restored=cli(self.scratch,"restore-backup",demo,"--db",destination)
        self.assertEqual(restored.returncode,0,restored.stderr)
        self.assertEqual(destination.read_bytes(),old)
        preserved=ManagedScope(self.scratch,destination.name); self.addCleanup(preserved.stop); preserved.start()
        status,view=preserved.json_call("GET","/api/state")
        self.assertEqual((status,view["schema"],view["summary"]["total"]),(200,1,"31500.45"))
        self.assertEqual((destination.read_bytes(),demo.read_bytes()),(old,old))
        setup_scope(self); opened,source,ref=addition(self)
        after,dependent=remove_addition(self,ref,"Связанное снятие","0.01")
        at_source,at_dep=opened["revision"],after["revision"]
        raw=self.app.checkpoint()
        broken=json.loads(self.app.request("GET","/api/backup")[2])
        left,right=broken["events"][at_source-1],broken["events"][at_dep-1]
        left.update(action="change-proposed",changeId=dependent["id"])
        right.update(action="change-approved",changeId=source["id"])
        next(c for c in broken["changes"] if c["id"]==source["id"])["decidedRevision"]=at_dep
        altered=self.scratch/"Источник согласован позже.json"
        altered.write_text(json.dumps(broken,ensure_ascii=False),encoding="utf-8")
        before=altered.read_bytes(); no_target=self.scratch/"Сюда восстанавливать нельзя.json"
        for args in (("inspect-backup",altered),("restore-backup",altered,"--db",no_target)):
            invalid=cli(self.scratch,*args)
            self.assertNotEqual(invalid.returncode,0,invalid.stdout)
            self.assertNotIn("Traceback",invalid.stderr)
        self.assertFalse(no_target.exists())
        self.assertEqual((self.app.checkpoint(),altered.read_bytes()),(raw,before))


if __name__=="__main__":
    unittest.main()
