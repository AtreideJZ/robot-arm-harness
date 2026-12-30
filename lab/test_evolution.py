"""3.8 candidate policy isolation, profile selection and physical adapter checks."""
import json
from pathlib import Path
import unittest

from capability_profile import build
from evolution_monitor import execute_layout, observe_lower, physical
from test_lower import SPEC, stream


class TestEvolution(unittest.TestCase):
    def test_profile_selects_only_evidence_backed_monitor(self):
        profile, decision = build()
        self.assertEqual(profile["selected"]["component"], "lower_monitor")
        self.assertEqual(profile["selected"]["failures"], 4)
        self.assertEqual(decision["selected_component"], "lower_monitor")
        self.assertEqual(profile["dimensions"]["precedence"]["compliant"], 32)
        self.assertEqual(len(profile["hypothesis"]["evidence_pairs"]), 2)

    def test_directional_and_aperture_thresholds_have_distinct_roles(self):
        relaxed = dict(kind="axes", aperture_m=.003)
        stopped = observe_lower(stream({63:(.011, 0, 0)}), SPEC, relaxed)
        self.assertEqual(stopped["current"]["reason"], "possible_slip")
        self.assertNotIn("candidate", stopped)

        sensitive = dict(kind="axes", aperture_m=.00075)
        protected = observe_lower(stream({62:(.0105, 0, .0008)}), SPEC, sensitive)
        self.assertEqual(protected["candidate"]["reason"], "early_aperture")
        relaxed = observe_lower(stream({62:(.0105, 0, .0008)}), SPEC, relaxed)
        self.assertNotIn("candidate", relaxed)

    def test_strong_loss_and_release_alignment_cannot_be_relaxed(self):
        config = dict(kind="axes", aperture_m=.00075)
        strong = observe_lower(stream({62:(.03, 0, .02)}), SPEC, config)
        self.assertEqual(strong["candidate"]["reason"], "relative_motion_lost")
        aligned = observe_lower(stream(aligned=False), SPEC, config)
        self.assertEqual(aligned["current"]["reason"], "release_not_aligned")
        self.assertEqual(aligned["candidate"]["reason"], "release_not_aligned")

    def test_real_stopped_layout_and_candidate_physical_replay(self):
        design = json.loads(Path("results/phase3-7-design/design.json").read_text(encoding="utf-8"))
        layout = next(x for x in design["layouts"] if x["seed"] == 7800707)
        config = dict(kind="axes", aperture_m=.00075)
        current = json.loads(json.dumps(execute_layout(layout)))
        candidate = json.loads(json.dumps(execute_layout(layout, config)))
        physical(layout, current)
        physical(layout, candidate, config)
        self.assertFalse(current["result"]["success"])
        self.assertTrue(candidate["result"]["success"])
        self.assertEqual(current["trace"][:61], candidate["trace"][:61])
        self.assertEqual(current["actions"][:60], candidate["actions"][:60])


class TestEvolutionContract(unittest.TestCase):
    def test_selection_rejects_any_new_late_or_missed_loss(self):
        from evolution_select import eligible
        train = dict(candidate=80, losses=[], gains=[1, 2, 3, 4])
        development = dict(secure_false_stop=0, newly_late=0,
                           candidate_late_missed=53, current_late_missed=237)
        self.assertTrue(eligible(train, development))
        self.assertFalse(eligible(train, dict(development, newly_late=1)))
        self.assertFalse(eligible(dict(train, losses=[5]), development))
        self.assertFalse(eligible(train, dict(development, candidate_late_missed=237)))

    def test_frozen_validation_and_test_are_disjoint(self):
        from evolution_suite import frozen, history
        from pathlib import Path
        candidate = Path("results/phase3-8-candidate/candidate.json")
        validation = frozen(Path("results/phase3-8-validation-design"), candidate)
        test = frozen(Path("results/phase3-8-test-design"), candidate)
        self.assertEqual(len(validation), len(test), 80)
        self.assertEqual(len(history("test")), 936)
        self.assertFalse({x["start_id"] for x in validation} & {x["start_id"] for x in test})


class TestEvolutionRelease(unittest.TestCase):
    def test_saturated_validation_blocks_final_and_acceptance(self):
        from evolution_release import decide
        train = dict(passed=True, total=dict(gained=4, lost=0, instances=80))
        safety = dict(passed=True)
        validation = dict(passed=False, total=dict(instances=80))
        blocked = decide(train, safety, validation)
        self.assertEqual(blocked["action"], "keep_original")
        self.assertEqual(blocked["final_runs"], 0)
        self.assertIn("final_not_authorized", blocked["reasons"])
        validation["passed"] = True
        final = dict(passed=True, total=dict(instances=80))
        accepted = decide(train, safety, validation, final)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["final_runs"], 80)


if __name__ == "__main__":
    unittest.main()
