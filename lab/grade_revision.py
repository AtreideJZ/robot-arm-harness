"""Check each three-way intervention against its original choice and frozen physical controls."""
import argparse
from collections import Counter
from itertools import chain
from pathlib import Path
from statistics import mean

from audit_online import compare_run, read, records
from audit_planner import verify_dispatch
from audit_routes import digest
from demo import HERE, write_json, write_jsonl
from run_revision import CONDITIONS, PLANNERS, inputs, protocol


def reference(folder, fixed=False):
    base = HERE/"results"/folder
    path = base/("fixed.jsonl.gz" if fixed else "raw.jsonl.gz")
    meta = read(base/("receipt.json" if folder.endswith("-runs") else "verification.json"))
    if digest(path) != meta["fixed_sha256" if fixed else "raw_sha256"]:
        raise ValueError("Changed reference archive")
    return path


def key(layout):
    return layout["task"], layout["seed"], tuple(layout.get("goal_xy") or ())


def controls(paths, layouts):
    # The old paired design was sorted by group. Match on physical inputs, never by line.
    designed = {(r["case"]["task"], r["case"]["seed"], tuple(r["case"]["goal"])): r
                for r in records(paths["designed"])}
    others = chain(records(paths["natural"]), records(paths["diagnostic"]))
    old = chain(records(paths["online"]), records(paths["near_ties"]))
    for layout, free in zip(layouts, old, strict=True):
        if key(layout) != key(free["input"]):
            raise ValueError("Unexpected online reference")
        if layout["group"] == "designed":
            fixed = designed.pop(key(layout))
        else:
            fixed = next(others)
            if key(fixed["input"]) != key(layout):
                raise ValueError("Unexpected fixed reference")
        yield layout, free, fixed
    if designed or next(others, None):
        raise ValueError("Unused references")


def without(value, *keys):
    return {k: v for k, v in value.items() if k not in keys}


def same_initial(a, b):
    """Check every public input, candidate and proposal before disclosing the constraint."""
    for i in (0, 1):
        x, y = a["planning"][i], b["planning"][i]
        if (any(without(x[k], "request_id") != without(y[k], "request_id")
                for k in ("context", "proposal"))
                or any(x[k] != y[k] for k in ("decision", "planner", "planner_version", "candidates",
                                             "issued_version", "required_steps"))
                or "update" in x["context"] or "update" in y["context"]):
            raise AssertionError("An initial request, proposal or admission changed")
    if (a["trace"][:22] != b["trace"][:22] or a["actions"][:21] != b["actions"][:21]
            or a["checks"][:21] != b["checks"][:21]):
        raise AssertionError("Mismatched reset through lift")


def check_against_fixed(run, baseline, changed):
    for k in ("trace", "actions", "decisions"):
        if run[k] != baseline[k]:
            raise AssertionError(f"Mismatch against independent fixed order in {k}")
    result = run["result"]
    if changed:
        if result["checks"].get("visit_last") is not True:
            raise AssertionError("Required visits did not pass physical scoring")
        result = dict(result, checks=without(result["checks"], "visit_last"))
    if result != baseline["result"]:
        raise AssertionError("Base task score changed")
    for i, (actual, old) in enumerate(zip(run["checks"], baseline["checks"], strict=True)):
        if changed and i >= 21 and old["intent"]:
            old = dict(old, intent=dict(old["intent"], plan_version=old["intent"]["plan_version"]+1))
        if actual != old:
            raise AssertionError("Gate or monitor differed beyond the one withdrawn version")


def verify_run(run, free, fixed, last):
    events = run["planning"]
    verify_dispatch(run, events)
    same_initial(run, free)
    first = events[1]
    initial = free["result"]["route"]["order"]
    expected = initial if last is None else {"A": "BA", "B": "AB"}[last]
    kind = "free" if last is None else "reordered" if initial != expected else "reconfirmed"
    active = [e for e in events if "withdrawal" not in e]
    new = active[1]
    if (len(events) != 5 + int(last is not None) or len(active) != 5
            or [e["first_executed_step"] for e in active] != [1, 22, 35, 48, 61]
            or first["candidates"] != ["CarryTo(A)", "CarryTo(B)"]
            or first["decision"]["target"] != initial[0] or first["issued_version"] != 2
            or new["issued_version"] != (2 if last is None else 3)):
        raise AssertionError("Invalid execution boundary or original choice")
    if last is not None:
        ctx, original = new["context"], first["context"]
        update = dict(visit_last=last, previous_plan=first["proposal"]["plan"], withdrawn_version=2)
        withdrawal = first["withdrawal"]
        if (ctx["update"] != update or ctx["schema"] != "fetch-order-update-v1"
                or withdrawal["visit_last"] != last or withdrawal["step"] != 21
                or withdrawal["intent"] != dict(stage="carry", based_on_step=21, attempt_id=1, plan_version=2)
                or without(ctx, "update", "schema", "request_id", "plan_version")
                != without(original, "schema", "request_id", "plan_version")
                or ctx["request_id"] == original["request_id"] or ctx["plan_version"] != 2
                or new["candidates"] != [f"CarryTo({expected[0]})"]
                or new["required_steps"] != first["required_steps"]
                or new["proposal"]["estimates_m"] != first["proposal"]["estimates_m"]
                or any(e["context"].get("update") != update for e in events[2:])):
            raise AssertionError("No valid withdrawal and fresh request on the identical lift sample")
    for event in events:
        reply, context = event["proposal"], event["context"]
        if (event["rejection"] or event["revision_requested"] or event["fallback"]
                or reply["request_id"] != context["request_id"] or reply["plan_version"] != context["plan_version"]
                or reply["based_on_step"] != context["state"]["obs"]["step"]
                or context["check"] != run["checks"][reply["based_on_step"]]["monitor"]):
            raise AssertionError("Invalid request, evidence or fallback")
    targets = [*expected, "goal"]
    finish = "Hold" if run["result"]["task"] == "hold" else "Place"
    suffix = [f"CarryTo({t})" for t in targets] + [finish]
    for i, event in enumerate(active[1:4]):
        actions = run["actions"][21+13*i:34+13*i]
        if (event["proposal"]["plan"] != suffix[i:] or event["proposal"]["target"] != targets[i]
                or event["decision"]["target"] != targets[i] or event["arrival"]["target"] != targets[i]
                or not event["arrival"]["confirmed"] or event["context"]["state"]["visited"] != targets[:i]
                or any(a["target_id"] != targets[i] for a in actions)):
            raise AssertionError("Proposal did not reach physical checkpoints in order")
    check_against_fixed(run, fixed[expected], last is not None)
    divergence = next((i for i, (a,b) in enumerate(zip(free["actions"], run["actions"]),1)
                       if a["applied_action"] != b["applied_action"]), None)
    if divergence != (22 if kind == "reordered" else None):
        raise AssertionError("First actual motion change disagrees with order revision")
    result = run["result"]
    return dict(kind=kind, visit_last=last, initial=initial, final=result["route"]["order"],
                issued_version=new["issued_version"], first_difference=divergence,
                action_22=run["actions"][21]["applied_action"], steps=result["steps"],
                success=result["success"], reason=result["end_reason"], requests=len(events),
                physical_order=result["checks"]["physical_order"], carry_xy_m=result["route"]["carry_xy_m"],
                stale_rejected=first.get("withdrawal", {}).get("gate", {}).get("reason") == "stale_plan",
                stop=run["checks"][-1] if not result["success"] else None,
                replan_ms=new["elapsed_ms"] if last else None,
                delta_m_vs_free=(result["route"]["carry_xy_m"]-free["result"]["route"]["carry_xy_m"]
                                 if result["success"] and free["result"]["success"] else None))


def summarize(rows):
    changes = [x for x in rows if x["kind"] != "free"]
    valid = [x["delta_m_vs_free"] for x in changes
             if x["kind"] == "reordered" and x["delta_m_vs_free"] is not None]
    return dict(runs=len(rows), success=sum(x["success"] for x in rows),
                requests=sum(x["requests"] for x in rows), actions=sum(x["steps"] for x in rows),
                updates=len(changes), stale_blocked=sum(x["stale_rejected"] for x in changes),
                compliant=sum(x["physical_order"] and x["final"][1] == x["visit_last"] for x in changes),
                first_difference_22=sum(x["first_difference"]==22 for x in changes),
                mean_replan_ms=mean(x["replan_ms"] for x in changes) if changes else None,
                comparable_reorders=len(valid), mean_delta_m=mean(valid) if valid else None,
                routes=Counter(x["final"] for x in rows))


def grade(source, out):
    receipt = read(source/"receipt.json")
    manifest = read(source/"manifest.json")
    if (digest(source/"manifest.json") != receipt["manifest_sha256"]
            or digest(source/"raw.jsonl.gz") != receipt["raw_sha256"]
            or manifest["protocol"] != protocol() or manifest["layouts"] != inputs()):
        raise ValueError("Collector, layouts, conditions or archive changed")
    paths = dict(online=reference("phase3-2-2-runs"), near_ties=reference("phase3-2-2-lift"),
                 designed=reference("phase3-2-1-sweep"), natural=reference("phase3-2-2-controls", True),
                 diagnostic=reference("phase3-2-2-lift-controls", True))
    archived = records(source/"raw.jsonl.gz")
    cases = []
    for layout, old, fixed in controls(paths, manifest["layouts"]):
        for name in PLANNERS:
            triple = next(archived)
            if triple["layout"] != layout or triple["planner"] != name or triple["runs"].keys() != CONDITIONS.keys():
                raise ValueError("Invalid triple")
            free = triple["runs"]["unchanged"]
            compare_run(free, old[name])
            same_initial(free, old[name])
            for condition, last in CONDITIONS.items():
                score = verify_run(triple["runs"][condition], free, fixed, last)
                cases.append(dict(**layout, planner=name, condition=condition, **score))
    if next(archived, None) or len(cases) != receipt["runs"]:
        raise ValueError("Incomplete batch")
    groups = {"all": summarize(cases)}
    for field in ("kind", "condition", "group", "planner"):
        groups[field] = {k: summarize([c for c in cases if c[field] == k])
                         for k in sorted({c[field] for c in cases})}
    failures = [c for c in cases if not c["success"]]
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out/"cases.jsonl", cases)
    write_json(out/"failures.json", failures)
    report = dict(**receipt, groups=groups, no_update_regressions=groups["kind"]["free"]["runs"],
                  fixed_matches=len(cases), references={k: digest(p) for k, p in paths.items()},
                  cases_sha256=digest(out/"cases.jsonl"), script_sha256=digest(Path(__file__)))
    write_json(out/"verification.json", report)
    print(groups["all"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    grade(args.source, args.out)
