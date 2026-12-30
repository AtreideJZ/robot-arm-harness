"""3.7 reset-only design, independent evidence and deterministic replay checks."""
from copy import deepcopy
import json
from math import dist
from pathlib import Path
import tempfile
import unittest

from capability_baseline import (A, B, PER_TASK, TASKS, contract, endpoint, estimates, execute,
                                 freeze, frozen, global_order)
from capability_followup import is_stop
from capability_grade import case, repeat_check, summarize
from capability_replay import replay
from harness.experience import identifier


class TestCapability(unittest.TestCase):
    def test_ten_task_contract_and_directed_geometry(self):
        self.assertEqual([t["task_id"] for t in TASKS], list(range(1, 11)))
        self.assertEqual(PER_TASK, {"pilot": 2, "train": 8})
        self.assertEqual(contract("train")["revision_per_kind"], 4)
        self.assertEqual(len({t["key"] for t in TASKS}), 10)
        for start, order in (([1.40, .85], "AB"), ([1.40, .65], "BA")):
            goal = endpoint(start, order, 0)
            self.assertIsNotNone(goal)
            self.assertEqual(global_order(start, goal), order)
            self.assertGreaterEqual(dist(start, goal), .11)

    def test_pilot_freeze_excludes_history_and_detects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"design"
            freeze("pilot", folder)
            layouts = frozen(folder)
            self.assertEqual(len(layouts), 20)
            self.assertEqual(len({x["start_id"] for x in layouts}), 20)
            for spec in TASKS:
                rows = [x for x in layouts if x["key"] == spec["key"]]
                self.assertEqual(len(rows), 2)
                if spec["visit_last"]:
                    self.assertEqual({x["expected_revision"] for x in rows},
                                     {"reordered", "reconfirmed"})
            path = folder/"design.json"
            design = json.loads(path.read_text(encoding="utf-8"))
            design["layouts"][0]["seed"] += 1
            path.write_text(json.dumps(design), encoding="utf-8")
            with self.assertRaises(ValueError):
                frozen(folder)

    def test_real_revision_case_and_deterministic_comparison(self):
        run = json.loads(json.dumps(execute("hold", 2019, visit_last="A")))
        first = run["trace"][0]
        start, goal = first["block"][:2], first["goal"]
        layout = dict(task_id=9, key="revise_hold_A", instance=0, task="hold", seed=2019,
                      goal_xy=None, visit_last="A", expected_revision="reordered",
                      reset_xy=start, start_id=identifier(start), goal_xyz=goal,
                      reset_global_order=global_order(start, goal[:2]),
                      reset_estimates_m=estimates(start, goal[:2]),
                      first_legs_m=dict(A=dist(start, A), B=dist(start, B)))
        row = case(layout, run, 1)
        self.assertTrue(row["success"])
        self.assertEqual(row["initial_order"], "AB")
        self.assertEqual(row["final_order"], "BA")
        self.assertEqual(row["revision_kind"], "reordered")
        self.assertTrue(row["checkpoint_compliant"])
        self.assertTrue(row["visit_last_compliant"])
        failed = dict(row, success=False)
        self.assertEqual(summarize([failed])["compliant_but_failed"], 1)

        self.assertFalse(is_stop({"run": run}))
        stopped = deepcopy(run)
        stopped["result"]["end_reason"] = "gate_blocked"
        self.assertTrue(is_stop({"run": stopped}))
        repeated = deepcopy(run)
        repeated["planning"][0]["context"]["request_id"] = "different"
        repeated["planning"][0]["proposal"]["request_id"] = "different"
        repeated["planning"][0]["elapsed_ms"] = 999
        self.assertTrue(repeat_check(run, repeated)["physics_equal"])
        self.assertTrue(repeat_check(run, repeated)["planning_equal"])
        repeated["actions"][0]["applied_action"][0] += 1
        self.assertFalse(repeat_check(run, repeated)["physics_equal"])


class TestCapabilityReplay(unittest.TestCase):
    def test_fresh_replay_and_tamper_rejection(self):
        run = json.loads(json.dumps(execute("hold", 2019, visit_last="A")))
        layout = dict(task="hold", seed=2019, goal_xy=None)
        self.assertEqual(replay(layout, run), len(run["trace"]))
        run["trace"][1]["block"][0] += 1
        with self.assertRaises(ValueError):
            replay(layout, run)


if __name__ == "__main__":
    unittest.main()
