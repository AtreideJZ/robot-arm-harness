"""Read-only cross-check of the sealed online trials against independent AB and BA runs."""
import argparse
from collections import Counter
from math import dist
from pathlib import Path
from statistics import mean

from audit_online import compare_run, old_batch, read, records, sealed
from audit_planner import verify_dispatch
from audit_routes import digest, winner
from demo import write_json, write_jsonl
from harness.checkpoints import ORDERS, POINTS
from run_online import PLANNERS


def public(event):
    return {k: v for k, v in event["context"].items() if k != "request_id"}


def verify_choice(name, run, fixed):
    events, trace = run["planning"], run["trace"]
    verify_dispatch(run, events)
    result = run["result"]
    finish = "Place" if result["task"] == "place" else "Hold"
    pick, lift = events[:2]
    obs = public(lift)["state"]["obs"]
    if (pick["proposal"]["plan"] != ["Pick", "CarryTo(?)", "CarryTo(?)", "CarryTo(goal)", finish]
            or "estimates_m" in pick["proposal"] or lift["candidates"] != ["CarryTo(A)", "CarryTo(B)"]
            or lift["context"]["check"]["verdict"] != "held" or obs["step"] != 21
            or lift["first_executed_step"] != 22):
        raise AssertionError("Expected a deferred choice at a confirmed lift")

    # Recompute from the logged physical state, without the planner's cost function.
    start, goal = trace[21]["block"][:2], trace[21]["goal"][:2]
    estimates = []
    for sequence in ORDERS:
        a, b = (dict(POINTS)[key] for key in sequence)
        legs = [dist(start, a), dist(a, b), dist(b, goal)]
        estimates.append(legs[0] if name == "greedy" else sum(legs))
    expected = winner(*estimates)
    if expected == "tie":
        expected = "AB"
    targets = [*expected, "goal"]
    proposal = lift["proposal"]
    suffix = [f"CarryTo({t})" for t in targets] + [finish]
    if (proposal["estimates_m"] != estimates or proposal["plan"] != suffix
            or result["route"]["order"] != expected or len(events) > 5):
        raise AssertionError("Observed state, costs and selected order disagree")
    for i, event in enumerate(events):
        ctx, reply = event["context"], event["proposal"]
        step = [0, 21, 34, 47, 60][i]
        row, state = trace[step], ctx["state"]
        if (event["planner_version"] != PLANNERS[name].version or ctx["memory_refs"]
                or ctx["schema"] != "fetch-online-v1" or state["obs"]["step"] != step
                or state["obs"]["block_xyz_m"] != row["observation"][3:6]
                or state["obs"]["goal_xyz_m"] != row["goal"]
                or ctx["check"] != run["checks"][step]["monitor"]
                or state["visited"] != targets[:max(i-1, 0)]
                or reply["based_on_step"] != step or reply["request_id"] != ctx["request_id"]
                or reply["plan_version"] != ctx["plan_version"] or event["revision_requested"]
                or event["rejection"] or (i and reply["plan"] != suffix[i-1:])):
            raise AssertionError("Stale input, unexpected revision or invalid continuation")
        if 1 <= i <= 3:
            target = targets[i-1]
            actions = run["actions"][step:event["last_executed_step"]]
            if (reply["target"] != target or event["decision"]["target"] != target
                    or run["decisions"][i]["target_id"] != target
                    or any(a["target_id"] != target or a["applied_action"] != trace[a["step"]]["action"]
                           for a in actions)):
                raise AssertionError("Target lost between proposal and physical dispatch")
    compare_run(run, fixed[expected])
    return dict(order=expected, estimates_m=estimates, success=result["success"],
                steps=result["steps"], path_m=result["route"]["carry_xy_m"],
                requests=len(events), elapsed_ms=sum(e["elapsed_ms"] for e in events),
                rejections=sum(e["rejection"] is not None for e in events),
                revisions=sum(e["revision_requested"] for e in events),
                fallbacks=sum(e["fallback"] for e in events),
                choice_ms=lift["elapsed_ms"], first_action=run["actions"][21]["applied_action"])


def grade_pair(pair, fixed, group):
    a, b = pair["greedy"], pair["global"]
    if (public(a["planning"][1]) != public(b["planning"][1])
            or any(a["actions"][:21] != other["actions"][:21] or a["trace"][:22] != other["trace"][:22]
                   for other in (b, fixed["AB"], fixed["BA"]))):
        raise AssertionError("Different lift states")
    case = dict(**pair["input"], group=group, start=a["trace"][21]["block"][:2],
                goal=a["trace"][21]["goal"][:2])
    for name in PLANNERS:
        case[name] = verify_choice(name, pair[name], fixed)
    different = case["greedy"]["order"] != case["global"]["order"]
    divergence = next((i for i, (x, y) in enumerate(zip(a["actions"], b["actions"]), 1)
                       if x["applied_action"] != y["applied_action"]), None)
    if divergence != (22 if different else None):
        raise AssertionError("First actual divergence did not match selection")
    case.update(disagree=different, first_different_step=divergence)
    for order in ORDERS:
        result = fixed[order]["result"]
        case[order] = dict(success=result["success"], steps=result["steps"], reason=result["end_reason"],
                           path_m=result["route"]["carry_xy_m"])
        if not result["success"]:
            case[order]["stop"] = fixed[order]["checks"][-1]
    case["shorter"] = (winner(*(case[k]["path_m"] for k in ORDERS))
                       if all(case[k]["success"] for k in ORDERS) else None)
    case["saved_m"] = (case["greedy"]["path_m"] - case["global"]["path_m"]
                       if all(case[k]["success"] for k in PLANNERS) else None)
    return case


def summarize(cases):
    paired = [c for c in cases if c["saved_m"] is not None]
    ranked = [c for c in cases if c["shorter"] in ORDERS]
    saved = mean(c["saved_m"] for c in paired) if paired else None
    summary = dict(layouts=len(cases), online_pairs=len(paired), comparable_ab_ba=len(ranked),
                   fixed_successes=sum(c[k]["success"] for c in cases for k in ORDERS),
                   disagreements=sum(c["disagree"] for c in cases), mean_saved_m=saved)
    for name in PLANNERS:
        trials = [c[name] for c in cases]
        summary[name] = dict(successes=sum(t["success"] for t in trials),
            orders=Counter(t["order"] for t in trials), steps=Counter(t["steps"] for t in trials),
            shorter=sum(c[name]["order"] == c["shorter"] for c in ranked),
            mean_m=mean(c[name]["path_m"] for c in paired) if paired else None,
            requests=sum(t["requests"] for t in trials),
            mean_planning_ms=mean(t["elapsed_ms"] for t in trials),
            mean_choice_ms=mean(t["choice_ms"] for t in trials))
    summary["relative_saving"] = saved / summary["greedy"]["mean_m"] if paired else None
    return summary


def grade(source, controls, out):
    receipt, inputs = sealed(source)
    report = read(controls/"verification.json")
    archive = controls/"fixed.jsonl.gz"
    original = old_batch("phase3-2-1-sweep")
    if (receipt != report["online"] or digest(archive) != report["fixed_sha256"]
            or digest(original) != report["sources"]["phase3-2-1-sweep"]
            or digest(Path(__file__).with_name("audit_online.py")) != report["script_sha256"]):
        raise ValueError("Mismatched controls")
    old = {(r["case"]["task"], r["case"]["seed"], tuple(r["case"]["goal"])): r
           for r in records(original)}
    new = iter(records(archive))
    cases = []
    for layout, pair in zip(inputs, records(source/"raw.jsonl.gz"), strict=True):
        if pair["input"] != layout:
            raise ValueError("Online run out of sequence")
        if layout["goal_xy"] is None:
            fixed = next(new)
            if fixed["input"] != layout:
                raise ValueError("Unmatched natural reset")
            group = "natural"
        else:
            fixed = old.pop((layout["task"], layout["seed"], tuple(layout["goal_xy"])))
            group = fixed["case"]["group"]
        cases.append(grade_pair(pair, fixed, group))
    if old or next(new, None):
        raise ValueError("Extra control layouts")
    groups = {k: [c for c in cases if c["group"] == k] for k in ("conflict", "control", "natural")}
    groups["designed"] = [c for c in cases if c["group"] != "natural"]
    groups["natural_disagree"] = [c for c in groups["natural"] if c["disagree"]]
    groups["natural_both_fixed_passed"] = [c for c in groups["natural"] if c["shorter"] is not None]
    groups["all"] = cases
    summary = {k: summarize(v) for k, v in groups.items() if v}
    flags = {k: sum(c[n][k] for c in cases for n in PLANNERS)
             for k in ("rejections", "revisions", "fallbacks")}
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out/"cases.jsonl", cases)
    write_json(out/"verification.json", dict(
        **receipt, cases_sha256=digest(out/"cases.jsonl"), grade_sha256=digest(Path(__file__)),
        controls_sha256=digest(controls/"verification.json"), regression=report["regression"],
        same_lift_pairs=len(cases), matched_fixed_runs=len(cases)*2, matched=report["matched"],
        applied_action_divergence=Counter(str(c["first_different_step"]) for c in cases),
        **flags, groups=summary))
    for key, s in summary.items():
        print(key, s["layouts"], "pairs,", s["disagreements"], "disagreements,",
              s["mean_saved_m"], "m saved on average")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--controls", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    grade(args.source, args.controls, args.out)
