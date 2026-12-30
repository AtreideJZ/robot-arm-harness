"""3.9 targeted rule, comparison gate and independent split checks."""
import json
from pathlib import Path
import tempfile
import unittest

from generation_compare import compare
from generation_suite import frozen, history
from task_generation import features, matches


class TestGeneration(unittest.TestCase):
    def test_rule_covers_training_failures_without_validation_labels(self):
        rule = json.loads(Path("results/phase3-9-rule/rule.json").read_text(encoding="utf-8"))
        selected = rule["selected"]
        cases = [json.loads(s) for s in Path("results/phase3-7-grade/cases.jsonl").read_text(
            encoding="utf-8").splitlines()]
        free = [r for r in cases if r["task"] == "place" and r["revision_kind"] == "free"]
        predicted = [r for r in free if matches(selected, features(r))]
        self.assertEqual(len(predicted), 22)
        self.assertTrue(all(matches(selected, features(r)) for r in free
                            if r["gate_reason"] == "possible_slip"))

    def test_comparison_requires_discrimination_and_candidate_gain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ordinary, targeted, out = root/"ordinary", root/"targeted", root/"out"
            ordinary.mkdir()
            targeted.mkdir()
            base = dict(candidate_sha256="same", total=dict(current=80, gained=0, lost=0, extra_steps=0),
                        current_tasks={"task":dict(current=8)})
            new = dict(candidate_sha256="same", total=dict(current=76, gained=4, lost=0, extra_steps=44),
                       discrimination=dict(mixed_cells=2), cells={})
            (ordinary/"verification.json").write_text(json.dumps(base), encoding="utf-8")
            (targeted/"verification.json").write_text(json.dumps(new), encoding="utf-8")
            compare(ordinary, targeted, out)
            self.assertTrue(json.loads((out/"comparison.json").read_text(encoding="utf-8"))["passed"])
            new["total"].update(current=80, gained=0)
            (targeted/"verification.json").write_text(json.dumps(new), encoding="utf-8")
            with self.assertRaises(FileExistsError):
                compare(ordinary, targeted, out)

    def test_targeted_and_final_are_disjoint_and_balanced(self):
        rule = Path("results/phase3-9-targeted-design/rule.json")
        candidate = Path("results/phase3-9-targeted-design/candidate.json")
        targeted = frozen(Path("results/phase3-9-targeted-design"), rule, candidate)
        final = frozen(Path("results/phase3-9-final-design"), rule, candidate)
        self.assertEqual(len(targeted), len(final), 80)
        self.assertEqual(len(history("final")), 1096)
        self.assertFalse({x["start_id"] for x in targeted} & {x["start_id"] for x in final})
        for arm in ("risk", "contrast"):
            self.assertEqual(sum(x["arm"] == arm for x in targeted), 40)
            self.assertEqual(sum(x["arm"] == arm for x in final), 40)


    def test_release_requires_final_authorization(self):
        from generation_release import release
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            comparison = root/"comparison.json"
            comparison.write_text(json.dumps(dict(passed=False, comparison={})), encoding="utf-8")
            release(comparison, None, root/"release")
            result = json.loads((root/"release/assessment.json").read_text(encoding="utf-8"))
            self.assertFalse(result["accepted"])
            self.assertEqual(result["final_runs"], 0)
            self.assertIn("final_not_authorized", result["reasons"])


    def test_v2_mixed_cells_use_actual_group_sizes(self):
        targeted = json.loads(Path("results/phase3-9-targeted-grade-v2/verification.json").read_text(
            encoding="utf-8"))
        final = json.loads(Path("results/phase3-9-final-grade-v2/verification.json").read_text(
            encoding="utf-8"))
        self.assertTrue(targeted["cells"]["AB_adjacent/contrast"]["mixed_baseline"])
        self.assertFalse(targeted["cells"]["BA_adjacent/contrast"]["mixed_baseline"])
        self.assertTrue(final["cells"]["AB_adjacent/contrast"]["mixed_baseline"])
        self.assertEqual(targeted["discrimination"]["mixed_cells"], 4)
        self.assertEqual(final["discrimination"]["mixed_cells"], 4)


if __name__ == "__main__":
    unittest.main()
