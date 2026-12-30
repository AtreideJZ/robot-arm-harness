"""3.5 first-alarm semantics, label independence and a matched CPU simulation probe."""
from copy import deepcopy
import json
import unittest

import gymnasium as gym
import numpy as np

import arm
from experience_data import online
from grade_lower import timing,truth,validate_branch
from harness.contracts import PublicObs,TaskSpec
from lower_shadow import LowerShadow,MODES,observe
from lower_trials import fixtures,intervention,run_branch


SPEC = TaskSpec("place",(1.3,.7,.42),.42,80)


def stream(overrides=None,aligned=True):
    for i in range(67):
        stage = ("reset" if not i else "grasp" if i<=14 else "lift" if i<=21
                 else "carry" if i<=60 else "lower")
        dx,dz,opening = (overrides or {}).get(i,(0,0,0))
        z = .42 if i<=14 else .55
        if i>=61 and aligned:
            z = .43
        yield stage,PublicObs(i,(1.3,.7,z+.01),(1.3+dx,.7,z+dz),(.02,.02+opening),SPEC.goal_xyz_m)


def ticks(start=0,length=0,table=None):
    return dict(fingers=[0 if start<=i<start+length else 2 for i in range(1,121)],
                table=[table is not None and i>=table for i in range(1,121)])


class LowerTests(unittest.TestCase):
    def test_horizontal_shift_and_latch(self):
        row=observe(stream({63:(.011,0,0)}),SPEC)
        self.assertEqual(row["first"]["current"],dict(step=63,reject=64,reason="possible_slip"))
        self.assertNotIn("current",row["samples"][-1]["decisions"])
        for k in MODES[1:]:
            self.assertIsNone(row["first"][k])

    def test_vertical_warning_is_separate(self):
        result=observe(stream({62:(0,-.006,0)}),SPEC)["first"]
        self.assertIsNone(result["current"])
        self.assertIsNone(result["wide"])
        for k in ("axes","axes_grip"):
            self.assertEqual(result[k]["reason"],"vertical_drift")

    def test_aperture_cue_and_strong_loss(self):
        result=observe(stream({64:(0,0,.005)}),SPEC)["first"]
        self.assertEqual(result["axes_grip"]["reason"],"early_aperture")
        self.assertIsNone(result["axes"])
        strong=observe(stream({62:(.03,0,.02)}),SPEC)["first"]
        self.assertTrue(all(v["reason"]=="relative_motion_lost" for v in strong.values()))

    def test_final_alignment_check_cannot_be_relaxed(self):
        first=observe(stream(aligned=False),SPEC)["first"]
        for event in first.values():
            self.assertEqual(event,dict(step=66,reject=67,reason="release_not_aligned"))

    def test_stale_state_and_carry_uncertainty_never_repaired(self):
        with self.assertRaises(ValueError):
            observe(stream({59:(.011,0,0)}),SPEC)
        watcher=LowerShadow(SPEC)
        initial=next(stream())
        watcher.observe(*initial)
        with self.assertRaises(ValueError):
            watcher.observe(*initial)
        with self.assertRaises(ValueError):
            observe(list(stream())[:-1],SPEC)

    def test_contact_truth_ignores_fixture_and_success_alone(self):
        self.assertEqual(truth(ticks(),True)["label"],"secure")
        self.assertEqual(truth(ticks(),False)["label"],"ambiguous")
        self.assertEqual(truth(ticks(5,4),True)["label"],"ambiguous")
        self.assertEqual(truth(ticks(5,5),True)["detail"],"recontact")
        self.assertEqual(truth(ticks(5,5,9),True)["label"],"ambiguous")
        self.assertEqual(truth(ticks(5,5,10),True)["detail"],"table_without_regrip")
        self.assertEqual(truth(ticks(116,5),True)["detail"],"still_air")
        with self.assertRaises(ValueError):
            truth(dict(fingers=[2],table=[False]),True)

    def test_early_stop_not_rewarded_and_touch_tie_is_late(self):
        data=truth(ticks(22,40,40),True)
        def event(step):
            return dict(step=step,reason="fixture")
        self.assertEqual(timing(event(61),data,62)["status"],"prior")
        self.assertEqual(timing(event(62),data,62)["status"],"late")
        self.assertEqual(timing(None,data,62)["status"],"miss")
        result=timing(event(62),truth(ticks(22,40,41),True),62)
        self.assertEqual((result["lead_ms"],result["delay_ms"],result["status"]),(2,36,"timely"))

    def test_release_deadline_is_last_observation(self):
        event=dict(step=66,reason="aperture_changed")
        data=truth(ticks(105,16),False)
        result=timing(event,data,66)
        self.assertEqual(result["status"],"timely")
        self.assertIsNone(result["lead_ms"])
        self.assertEqual(result["delay_ms"],30)

    def test_fixture_is_local_and_preserves_other_axes(self):
        actions=fixtures()
        self.assertEqual(len({x["name"] for x in actions}),18)
        original=np.array([.1,.2,.3,-1.])
        for f in actions:
            for s in range(60,76):
                change=np.nonzero(original!=intervention(original,f,s))[0].tolist()
                expected=([0 if f["kind"]=="lateral" else 3] if f["start"] and f["start"]<=s<=f["end"] else [])
                self.assertEqual(change,expected)
        self.assertEqual(original.tolist(),[.1,.2,.3,-1.])

    def test_known_pilot_actual_gate_and_hidden_contact_corruption(self):
        # Old layout only. None of the new diagnostic starts are training fixtures.
        x=dict(task="place",seed=500872,reset_xy=[1.487809536655661,.8989228976614335],
               goal_xy=[1.31,.7699617709191962],stratum="historical")
        active=json.loads(json.dumps(online(x)))
        x["goal_xyz"]=active["trace"][0]["goal"]
        with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env:
            f=fixtures()[0]
            b=run_branch(x,active,f,env)
            row=validate_branch(x,active,f,b,b)
            self.assertEqual(row["current"]["status"],"false_stop")
            self.assertEqual(row["current"]["alarm"],63)
            changed=deepcopy(b)
            changed["ticks"]["fingers"][19]=0
            with self.assertRaisesRegex(ValueError,"Tick mismatch"):
                validate_branch(x,active,f,changed,b)
            changed=deepcopy(b)
            changed["shadow"]["first"]["current"]=None
            with self.assertRaisesRegex(ValueError,"Shadow"):
                validate_branch(x,active,f,changed,b)
            pulse=fixtures()[3]
            other=run_branch(x,active,pulse,env)
            self.assertEqual(validate_branch(x,active,pulse,other,b)["truth"]["label"],"loss")
