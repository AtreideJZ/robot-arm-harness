"""3.8 isolated lower-monitor candidates and an active adapter outside the stable harness."""
from dataclasses import replace
import json
from time import perf_counter

import arm
from audit_planner import verify_dispatch
from grade_holdout import public
from harness.checkpoints import OnlineCheckpointTask
from harness.checks import Checks, Gate, Intent, Monitor
from harness.contracts import TaskSpec
from harness.dispatch import Planning
from harness.fetch import open_fetch
from harness.loop import execute
from harness.planner import GlobalPlanner
from harness.route_score import score_route
from lower_shadow import components

APERTURES = (.00075, .001, .0015, .002, .0025, .003)


def configs():
    return [dict(kind="wide", aperture_m=None)] + [
        dict(kind="axes", aperture_m=value) for value in APERTURES]


def name(config):
    return "wide" if config["kind"] == "wide" else f'axes_{config["aperture_m"]*1000:g}mm'


def warning(config, d):
    if config["kind"] == "wide":
        return "wide_drift" if d["total"] >= .012 else None
    if config["kind"] != "axes":
        raise ValueError("Unknown candidate")
    aperture = config["aperture_m"]
    if aperture is not None and abs(d["opening"]) >= aperture:
        return "early_aperture"
    if abs(d["z"]) >= .004:
        return "vertical_drift"
    if d["xy"] >= .012:
        return "horizontal_drift"
    return None


def observe_lower(samples, spec, config):
    monitor, gate = Monitor(spec), Gate(spec)
    stopped, expected, anchor = {}, 0, None
    for stage, obs in samples:
        step = obs.step
        if step != expected or step > 66:
            raise ValueError("Missing, stale or out-of-window observation")
        expected += 1
        if step in (0, 21, 34, 47, 60):
            gate.new_plan()
        check = monitor.observe(stage, obs, lift_complete=step == 21)
        if step == 21 and check.verdict == "held":
            anchor = obs
        if step < 60:
            if step >= 21 and check.verdict != "held":
                raise ValueError("Prior hold was not confirmed")
            continue
        if anchor is None or obs.goal_xyz_m != spec.goal_xyz_m \
                or stage != ("carry" if step == 60 else "lower"):
            raise ValueError("Invalid lower prefix")
        if step == 60 and check.verdict != "held":
            raise ValueError("Cannot enter lower with stale evidence")
        intent = Intent("release" if step == 66 else "lower", step, 1, gate.version)
        d = components(anchor, obs)
        for mode in ("current", "candidate"):
            if mode in stopped:
                continue
            verdict = check
            if mode == "candidate" and stage == "lower" and check.reason in {
                    "following", "possible_slip", "needs_new_lift"}:
                reason = warning(config, d)
                verdict = replace(check, verdict="unknown" if reason else "held",
                                  reason=reason or "following")
            advice = gate.review(intent, verdict, step)
            if not advice.allow:
                stopped[mode] = dict(step=step, reject=step+1, reason=advice.reason,
                                     delta_m=d)
    if expected != 67:
        raise ValueError("Expected step 60 through first release decision")
    return stopped


class CandidateChecks(Checks):
    def __init__(self, spec, initial, rows, config, *, enforce=True):
        self.config = config
        super().__init__(spec, initial, rows, enforce=enforce)

    def after(self, stage, obs, *, lift_complete):
        super().after(stage, obs, lift_complete=lift_complete)
        if stage == "lower" and self.check.reason in {"following", "possible_slip", "needs_new_lift"}:
            reason = warning(self.config, components(self.monitor.anchor, obs))
            self.check = replace(self.check, verdict="unknown" if reason else "held",
                                 reason=reason or "following")


def execute_layout(layout, config=None):
    actions, decisions, rows = [], [], []
    planning = Planning(GlobalPlanner())
    started = perf_counter()
    with open_fetch(layout["task"], layout["seed"], events=actions, goal_xy=layout["goal_xy"],
                    max_steps=80) as episode:
        spec = OnlineCheckpointTask.from_task(episode.spec)
        guard = (Checks(spec, episode.observation, rows, enforce=True) if config is None
                 else CandidateChecks(spec, episode.observation, rows, config, enforce=True))
        reason = execute(spec, episode.observation, episode.step, decisions=decisions,
                         checks=guard, planning=planning, visit_last=layout["visit_last"])
        guard.finish(reason)
    result, trace = episode.result(reason)
    first = next((d["target_id"] for d in decisions if d["next_skill"] == "CarryTo"), None)
    order = next((o for o in ("AB", "BA") if o[0] == first), None)
    result = score_route(spec, order, trace, result, visit_last=layout["visit_last"])
    record = dict(result=result, trace=trace, actions=actions, decisions=decisions,
                  checks=rows, planning=planning.events, wall_seconds=perf_counter()-started)
    verify_dispatch(record, planning.events)
    if len(trace) != len(rows) or len(actions) != len(trace)-1:
        raise AssertionError("Every action must account for one state transition")
    return record


def physical(layout, run, config=None):
    trace, result, events = run["trace"], run["result"], run["planning"]
    verify_dispatch(run, events)
    if (trace[0]["block"][:2] != layout["reset_xy"] or result["seed"] != layout["seed"]
            or any(x["goal"] != layout["goal_xyz"] for x in trace) or result["max_steps"] != 80):
        raise ValueError("Different physical input")
    spec = OnlineCheckpointTask.from_task(TaskSpec(layout["task"], tuple(layout["goal_xyz"]),
                                                   trace[0]["block"][2], 80))
    guard = (Checks(spec, public(trace[0]), [], enforce=True) if config is None
             else CandidateChecks(spec, public(trace[0]), [], config, enforce=True))
    for i, (row, action, check) in enumerate(zip(trace[1:], run["actions"], run["checks"][:-1], strict=True), 1):
        if (row["step"] != i or action["step"] != i or row["action"] != action["applied_action"]
                or row["action"] != action["requested_action"]
                or row.get("target_id") != action.get("target_id") or row["stage"] != action["stage"]):
            raise ValueError("Mismatched physical action")
        if i in (1, 22, 35, 48, 61):
            if i == 22 and layout["visit_last"]:
                guard.gate.new_plan()
                guard.gate.revoke()
            guard.gate.new_plan()
        approved = guard.before(Intent(row["stage"], i-1, 1, guard.gate.version), i-1)
        if not approved.allow:
            raise ValueError("Action beyond gate")
        guard.after(row["stage"], public(row), lift_complete=i == 21)
    stop = result["end_reason"]
    if stop == "gate_blocked":
        rejected = Intent(**run["checks"][-1]["intent"])
        if rejected.plan_version != guard.gate.version or guard.before(rejected, len(trace)-1).allow:
            raise ValueError("Gate denial did not reproduce")
    guard.finish(stop)
    if guard.rows != run["checks"]:
        raise ValueError("Monitor or gate evidence changed")
    scored = score_route(spec, result["route"]["order"], trace,
                         arm.evaluate(spec.task, trace, stop), visit_last=layout["visit_last"])
    if any(result[k] != v for k, v in json.loads(json.dumps(scored)).items()):
        raise ValueError("Score mismatch")
