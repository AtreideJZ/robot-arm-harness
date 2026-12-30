"""3.5 offline observers. Only public samples and the declared lower/release boundary."""
from dataclasses import replace
from math import hypot

from harness.checks import Gate, Intent, Monitor, offset
from harness.contracts import PublicObs, TaskSpec

MODES = ("current", "wide", "axes", "axes_grip")
LIMITS = dict(horizontal_m=.012, vertical_m=.004, wider_norm_m=.012, aperture_m=.003)


def components(anchor: PublicObs, sample: PublicObs):
    x,y,z = (a-b for a,b in zip(offset(sample),offset(anchor),strict=True))
    return dict(x=x,y=y,z=z,xy=hypot(x,y),total=hypot(x,y,z),
                opening=sum(sample.finger_joints)-sum(anchor.finger_joints))


def warning(mode, d):
    if mode=="wide":
        return "wide_drift" if d["total"]>=LIMITS["wider_norm_m"] else None
    if mode not in ("axes","axes_grip"):
        raise ValueError("Unknown shadow comparison")
    if mode=="axes_grip" and abs(d["opening"])>=LIMITS["aperture_m"]:
        return "early_aperture"
    if abs(d["z"])>=LIMITS["vertical_m"]:
        return "vertical_drift"
    if d["xy"]>=LIMITS["horizontal_m"]:
        return "horizontal_drift"
    return None


class LowerShadow:
    """Reproduce the installed Monitor and Gate; never submit or modify a command."""
    def __init__(self,spec: TaskSpec):
        if spec.task!="place" or spec.max_steps!=80 or spec.max_retries:
            raise ValueError("Requires the two-checkpoint place task")
        self.monitor = Monitor(spec)
        self.gate = Gate(spec)
        self.stopped = {}
        self.expected = 0
        self.anchor = None

    def observe(self,stage: str,obs: PublicObs):
        s = obs.step
        if s!=self.expected or s>66:
            raise ValueError("Missing, stale or out-of-window observation")
        self.expected+=1
        if s in (0,21,34,47,60):
            self.gate.new_plan()
        check = self.monitor.observe(stage,obs,lift_complete=s==21)
        if s==21 and check.verdict=="held":
            self.anchor=obs
        if s<60:
            if s>=21 and check.verdict!="held":
                raise ValueError("Prior hold was not confirmed")
            return None
        if (self.anchor is None or obs.goal_xyz_m!=self.gate.spec.goal_xyz_m
                or stage!=("carry" if s==60 else "lower")):
            raise ValueError("Invalid lower prefix")
        if s==60 and check.verdict!="held":
            raise ValueError("Cannot enter lower with stale evidence")
        intent = Intent("release" if s==66 else "lower",s,1,self.gate.version)
        d = components(self.anchor,obs)
        decisions = {}
        for mode in MODES:
            if mode in self.stopped:
                continue  # no second physical decision after a policy would have stopped
            verdict = check
            # Only the lower-stage norm test and its own latch can be replaced. Each
            # observer keeps an independent stop. No reset of stale/lost/invalid evidence.
            if (mode!="current" and stage=="lower" and check.reason in
                    {"following","possible_slip","needs_new_lift"}):
                reason = warning(mode,d)
                verdict = replace(check,verdict="unknown" if reason else "held",
                                  reason=reason or "following")
            advice = self.gate.review(intent,verdict,s)
            decisions[mode] = dict(allow=advice.allow,reason=advice.reason,monitor=verdict.reason)
            if not advice.allow:
                self.stopped[mode] = dict(step=s,reject=s+1,reason=advice.reason)
        return dict(step=s,next_stage=intent.stage,delta_m=d,decisions=decisions)


def observe(samples,spec):
    watcher = LowerShadow(spec)
    logs = []
    for stage,obs in samples:
        row = watcher.observe(stage,obs)
        if row:
            logs.append(row)
    if len(logs)!=7:
        raise ValueError("Expected step 60 through first release decision")
    return dict(samples=logs,first={k:watcher.stopped.get(k) for k in MODES})
