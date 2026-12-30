"""Offline scoring. Never read a planner claim or online confirmation as proof."""
from math import dist

from .checkpoints import CheckpointTask, OnlineCheckpointTask, ORDERS
from .skills import STEPS


def score_route(spec: CheckpointTask, order: str | None, trace, base, *, visit_last=None):
    if order is None and isinstance(spec, OnlineCheckpointTask):
        # No signed first segment. Do not invent an order or count an empty route as success.
        result = dict(base, success=False, checks=dict(base["checks"], declared_order=False,
                      physical_order=False, three_segments=False, carried_in_air=False),
                      route=dict(order=None, checkpoints=spec.checkpoints, radius_m=spec.radius_m,
                                 visits=[], carry_xy_m=None, carry_steps=0, base_success=base["success"]))
        if visit_last is not None:
            result["checks"]["visit_last"] = False
        return result
    if order not in ORDERS:
        raise ValueError("Expected AB or BA")
    checks = dict(base["checks"])
    carry = [row for row in trace if row["stage"] == "carry"]
    steps = STEPS["carry"]
    start = sum(STEPS[s] for s in ("approach", "descend", "grasp", "lift"))
    end = start + 3 * steps
    checks["three_segments"] = (
        [r["step"] for r in carry] == list(range(start + 1, end + 1))
        and all(i == r["step"] for i, r in enumerate(trace))
        and all(r["stage"] == "carry" or "target_id" not in r for r in trace))
    checks["carried_in_air"] = bool(carry) and all(
        r["fingers"] == 2 and not r["table"] for r in carry)
    visits = []
    for i, key in enumerate((*order, "goal")):
        segment = carry[i*steps:(i+1)*steps]
        position = spec.target(key)
        tail = segment[-2:] if len(segment) == steps else []
        errors = [dist(row["block"], position) for row in tail]
        visits.append(dict(expected=key, steps=[row["step"] for row in tail],
                           errors_m=errors, matched_ids=len(segment) == steps and all(
                               r.get("target_id") == key for r in segment),
                           reached=len(errors) == 2 and max(errors) <= spec.radius_m))
    checks["declared_order"] = all(v["matched_ids"] for v in visits)
    checks["physical_order"] = all(v["reached"] for v in visits)
    if visit_last is not None:
        checks["visit_last"] = (order[1] == visit_last and
                                all(v["matched_ids"] and v["reached"] for v in visits[:2]))
    # Only a completed carry has a comparable cost. Do not count lift or release drift.
    path = None
    if checks["three_segments"]:
        path = sum(dist(a["block"][:2], b["block"][:2])
                   for a, b in zip(trace[start:end], trace[start+1:end+1], strict=True))
    return dict(base, success=all(checks.values()), checks=checks, route=dict(
        order=order, checkpoints=spec.checkpoints, radius_m=spec.radius_m, visits=visits,
        carry_xy_m=path, carry_steps=len(carry), base_success=base["success"]))
