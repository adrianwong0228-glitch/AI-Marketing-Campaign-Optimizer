"""Synthetic cross-industry tests; no contest cases or external model calls."""
import unittest
from dataclasses import replace
from creative_grounding import cue_match, grounded_edit, still_brief, brief_focus
from experiment import creative
from requirements_map import fulfill, extract
from test_comparison_evidence import example


class GroundingTests(unittest.TestCase):
    def test_domain_switch(self):
        for copy,cta,event in [("Reserve a pottery lesson.","Reserve a seat","booking"),
                               ("Compare savings plans.","View plans","application"),
                               ("Explore the cloud tutorial.","Download guide","download")]:
            with self.subTest(copy=copy):
                element,edit,reference,controls=grounded_edit("Propose a follow-up creative test.",dict(ad_copy=copy,cta=cta),event)
                self.assertEqual(element,"lead sentence")
                self.assertIn(copy,edit)
                self.assertIn(cta,edit)
                self.assertIn(event,edit)
                self.assertEqual(reference,copy)
                self.assertIn("remaining copy",controls)
                self.assertNotIn("dealer",edit)

    def test_matching_cues(self):
        for cue in ["Book a lesson","View subscription plans","Collect your parcel"]:
            q=f"Propose a test of the video opening using '{cue}'."
            self.assertTrue(cue_match(cue,q,{}))
            self.assertFalse(cue_match("A random title",q,{}))
        self.assertFalse(cue_match("opening video", "Propose a test of the video opening.",{}))
        self.assertFalse(cue_match("Explore options", "Propose a test of the video opening.",{}))
        self.assertTrue(cue_match("Download guide", "Propose an opening test.", {"cta":"Download guide"}))

    def test_uses_brief_excerpt_not_invented(self):
        ad=dict(ad_copy="Explore the pottery lesson",cta="Book class")
        brief="Budget 100.\nPottery lesson bookings must be confirmed.\nOther unrelated text."
        exact="Pottery lesson bookings must be confirmed."
        self.assertEqual(brief_focus(brief,"",ad,"booking"),exact)
        self.assertIn(exact,grounded_edit("Propose a test.",ad,"booking",brief)[1])
        self.assertIn(exact,still_brief(ad,"booking","Try something new?",brief))

    def test_missing_evidence(self):
        edit=grounded_edit("Propose a test.",{},"booking")[1]
        self.assertIn("Do not launch",edit)
        self.assertIn("Obtain",still_brief({},"booking","Try now?"))

    def test_visual_change_is_conditional(self):
        el,edit,_,_=grounded_edit("Test a different crop.",dict(ad_copy="Reserve a lesson"),"booking")
        self.assertEqual(el,"framing")
        self.assertIn("only after inspecting",edit)
        self.assertIn("Do not invent",edit)

    def test_integrated_experiment_cross_industry(self):
        for product in ("pottery lesson","budget planner","garden workshop"):
            x=example()
            x.evidence["request"]=replace(x.evidence["request"],question="Propose a follow-up creative test.")
            ad=x.evidence["deliveries"][0]["ad"]
            ad.update(ad_copy="Explore the "+product+".",cta="Learn more")
            changes,tests,refs,issues,_=creative(x,{}, {},100)
            self.assertEqual(len(changes),1)
            self.assertIn(product,changes[0]["proposed_change"])
            self.assertIn("tailor treatment to brief",issues)
            self.assertEqual(len(tests[0]["varied"]),1)
            self.assertIn("CTA",tests[0]["held_fixed"])

    def test_peer_brief_client_evidence(self):
        for product in ("pottery lesson","budget planner","garden workshop"):
            x=example()
            x.evidence["request"]=replace(x.evidence["request"],question="Suggest a brief for one new still-image and one idea worth borrowing.")
            ad=x.evidence["deliveries"][1]["ad"]
            ad.update(ad_copy="Explore the "+product+".",cta="Learn more")
            x.evidence["peers"]=[dict(ad=dict(ad_id="peer",ad_copy="Want an unrelated product?"))]
            plan=dict(allocations_json=[dict(scope=dict(scope_id="demo-scope-1"),ad_variant_id=ad["ad_id"])],
                      creative_recommendations_json=[],evidence_refs_json=[],rationale="")
            fulfill(x,plan,extract(x))
            edit=plan["creative_recommendations_json"][0]["proposed_change"]
            self.assertIn(product,edit)
            self.assertNotIn("unrelated product",edit)
            self.assertIn(ad["ad_id"],{ref["source_id"] for ref in plan["evidence_refs_json"]})
            fulfill(x,plan,extract(x))
            self.assertEqual(len(plan["creative_recommendations_json"]),1)

    def test_no_eligible_base_for_still_brief(self):
        x=example()
        x.evidence["request"]=replace(x.evidence["request"],question="Suggest a brief for one new still-image and one idea worth borrowing.")
        for scope in x.evidence["scopes"]: scope["eligible"]=False
        x.evidence["peers"]=[dict(ad=dict(ad_id="peer",ad_copy="Try now?"))]
        plan=dict(allocations_json=[],creative_recommendations_json=[],evidence_refs_json=[],rationale="")
        fulfill(x,plan,extract(x))
        self.assertIn("Obtain the client's approved",plan["creative_recommendations_json"][0]["proposed_change"])

if __name__=="__main__":
    unittest.main()
