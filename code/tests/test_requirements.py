import io
import unittest
from types import SimpleNamespace as Obj
from fractions import Fraction
from api import Trace
from budget import Booking
from packages import compile_menu, verify_menu, menu
from optimization import solve, Problem
from production import correct
from completeness import completeness
from requirements_map import fulfill,extract


class RequirementTests(unittest.TestCase):
    def setUp(self):
        req=Obj(case_id="local",objective="max_confirmed_outcomes",secondary_limit_pct=10,
                secondary_operator="<=",secondary_metric="loss",budget_usd=80,success_event="order",
                question=("Fixed booking options. Spend $40 on ad_1 in East for 9 qualifying orders "
                          "from 20 installs with 3 expected uninstalls. Spend $40 on ad_2 in West for "
                          "7 qualifying orders from 20 installs with 1 expected uninstall. "
                          "Spend $30 on East ad_1 for 6 qualifying orders and $35 on West ad_2 for 6. "
                          "Projects 1 uninstall from 15 East installs and 1 from 15 West installs. "
                          "Buy each at most once. Bundle overlaps both standalone buys. Cannot be prorated. "
                          "Apply the 10% secondary limit using combined projected counts."))
        self.d=dict(request=req,limits=[],peers=[],scopes=[],deliveries=[])
        for region,ad in (("East","ad_1"),("West","ad_2")):
            self.d["scopes"].append(dict(region=region,scope_id=region,eligible=True,max_spend_usd=45,
                                         channel="feed",device="desktop",country="US",os="web",language="en",audience="local"))
            self.d["deliveries"].append(dict(delivery=dict(scope_id=region,delivery_id=region),ad=dict(ad_id=ad),
                                             outcome_reports=[],ab_tests=[]))

    def run_menu(self):
        b=Booking(Problem(8000,(),()),[],(),(),{})
        compile_menu(self.d,b)
        p=solve(b.problem)
        verify_menu(self.d,p.amounts)
        return p

    def test_combined(self):
        self.assertEqual(self.run_menu().value,16)

    def test_local_cap(self):
        self.d["request"].question+=" Also a 12% uninstall cap in every funded market."
        self.assertEqual(self.run_menu().remaining,1500)

    def test_non_prorated(self):
        with self.assertRaises(ValueError):
            verify_menu(self.d,{("East","ad_1"):4200,("West","ad_2"):3800})

    def test_incomplete_terms(self):
        self.d["request"].question=self.d["request"].question.replace("cannot be prorated".capitalize(),"")
        with self.assertRaises(ValueError):
            menu(self.d)

    def test_cap(self):
        self.d["scopes"][0]["max_spend_usd"]=25
        self.assertEqual(self.run_menu().value,7)

    def test_explain_and_repair(self):
        r=self.d["request"]
        r.question="Which creative earns the next spend?"
        self.d["scopes"]=self.d["scopes"][:1]
        self.d["deliveries"]=self.d["deliveries"][:1]
        m=Obj(sources=("local","East"),scope_id="East",ad_id="ad_1",delivery_id="East",
              spend=Fraction(5),outcomes=2,primary=2,secondary=Fraction(10),meets_limit=True,
              secondary_report=Obj(row=dict(numerator=1,denominator=10),status="confirmed"),
              outcome_report=Obj(status="confirmed"),reservation_only=False)
        x=Obj(evidence=self.d,metrics=[m])
        p=dict(case_id="local",rationale="",allocations_json=[dict(scope=dict(scope_id="East"),
               ad_variant_id="ad_1",allocation_usd=45)],evidence_refs_json=[],creative_recommendations_json=[],
               comparisons_json=[],decision_metrics_json=[],unallocated_budget_usd=35)
        trace=Trace(io.StringIO(),"local")
        self.assertEqual(len(extract(x)),2)
        clear,issues=correct(p,x,None,trace,lambda:completeness(x,p))
        self.assertEqual(clear,{"creative"})
        self.assertFalse(issues)
        self.assertEqual(trace.stream.getvalue().count("targeted_retry"),1)
        p["rationale"]=p["rationale"].replace("yield 0.4","yield 0.9")
        with self.assertRaisesRegex(ValueError,"numeric mismatch"):
            completeness(x,p)

    def test_peer_inspiration_uses_client_evidence(self):
        request=Obj(case_id="synthetic",question="Suggest one idea worth borrowing.",
                    objective="max_confirmed_outcomes",secondary_limit_pct=5,
                    secondary_operator="<=",secondary_metric="refund_rate",
                    budget_usd=25,success_event="booking")
        evidence=dict(request=request,limits=[],deliveries=[],scopes=[],
                      peers=[dict(ad=dict(ad_id="synthetic-peer",
                                          ad_copy="Synthetic peer offer: limited-time bonus."))])
        analysis=Obj(evidence=evidence,metrics=[])
        plan=dict(allocations_json=[],creative_recommendations_json=[],
                  evidence_refs_json=[],rationale="")
        fulfill(analysis,plan,extract(analysis))
        change=plan["creative_recommendations_json"][0]["proposed_change"]
        self.assertIn("client's own approved brief",change)
        self.assertNotIn("limited-time bonus",change)
