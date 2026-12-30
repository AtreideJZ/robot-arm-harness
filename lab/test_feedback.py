import unittest
import json
from collections import Counter
from feedback_policy import (ARMS, CELLS, assign, choose, decide, first, next_action,
                             options, residual)
from feedback_run import TRAIN, manifest, checkpoint
from blind_data import write
import tempfile
from pathlib import Path


def example(phase,gains,base=False,original=False):
    return dict(phase=phase,original=dict(controlled=original),
                metrics={m:dict(controlled=(base if m=="base" else m in gains),
                                steps=["none"],reads=1) for m in options("base")})


class FeedbackTests(unittest.TestCase):
    def test_change_feedback_changes_choice(self):
        for m in ("base+stop","25.0","all"):
            rows = [example(p,[m]) for p in (0,38)]
            self.assertEqual(choose(rows,"base")["selected"],m)
        self.assertEqual(choose([example(p,[]) for p in (0,38)],"base")["selected"],"base")

    def test_veto_at_either_view(self):
        for p in (0,38):
            for old,raw in [(True,False),(False,True)]:
                rows = [example(j,["25.0"]) for j in (0,38)] + [example(p,[],old,raw)]
                self.assertEqual(choose(rows,"base")["selected"],"base")

    def test_one_edit(self):
        self.assertNotIn("25.0+stop",options("base"))
        self.assertIn("25.0+stop",options("25.0"))
        self.assertEqual(options("all+stop"),["all+stop"])
        self.assertNotIn("base",options("25.0"))

    def test_stop_requires_evidence(self):
        q = dict(symptom="gate_stop",finding="unknown",at_step=None,refs=[])
        m = "base+stop"
        req = first(q,m,0)
        self.assertEqual(req["first"],"dense")
        self.assertIsNone(next_action(q,m,req,dict(mismatch=False)))
        self.assertEqual(next_action(q,m,req,dict(mismatch=True)),"fast")
        with self.assertRaises(ValueError):
            first(dict(q,seed=7),m,0)

    def test_reference_policies(self):
        for r in map(json.loads,TRAIN.read_bytes().splitlines()):
            for m,old in [("base","layered"),("all","inspect_all")]:
                req = first(r["input"],m,r["phase"])
                steps = [req["first"]]
                if req["review"]:
                    a = next_action(r["input"],m,req,r["records"][old]["receipt"])
                    if a:
                        steps.append(a)
                self.assertEqual(steps,r["metrics"][old]["steps"])

    def test_exclusion_and_sampler(self):
        s = manifest()
        self.assertEqual(len(s["excluded_next"]),2536)
        items = s["layouts"]["r2"]
        r = assign(items,"r2","random",{})
        for cell in CELLS:
            t = assign(items,"r2","targeted",{cell:1})
            self.assertEqual(Counter(x["name"] for x in t),{cell:40,"clean":40})
            self.assertEqual(t[40:],r[40:])
            self.assertEqual(r,assign(items,"r2","random",{cell:1}))
        f = assign(s["layouts"]["final"],"final","common",{})
        self.assertEqual(Counter(x["name"] for x in f),dict.fromkeys(CELLS,5)|{"clean":40})

    def test_tie_is_not_release(self):
        rows = [example(p,[]) for p in (0,38)]
        result = decide(rows,{a:["base","base"] for a in ARMS})
        self.assertEqual(result["winners"],["tie","tie"])
        self.assertFalse(any(d["opt_in"] for d in result["arms"].values()))

    def test_budget(self):
        rows = [example(p,["all"]) for p in (0,38)]
        rows[1]["metrics"]["all"]["steps"] *= 3
        with self.assertRaises(ValueError):
            choose(rows,"base")

    def test_swapped_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"audit.json"
            write(path,dict(verification="r1"))
            with self.assertRaises(ValueError):
                checkpoint(path,dict(verification="r2"),False)
