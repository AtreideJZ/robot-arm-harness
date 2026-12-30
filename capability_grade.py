"""3.7 independently replay public checks and grade the frozen capability baseline."""
import argparse
from collections import Counter
from itertools import combinations
import json
from math import dist
from pathlib import Path
from statistics import mean

from audit_online import read, records
from audit_routes import digest
from capability_baseline import TASKS, frozen
from demo import write_json, write_jsonl
from grade_holdout import physical


def initial_order(events):
    for event in events:
        if event["context"]["state"]["completed"] != "Pick":
            continue
        proposal = event.get("proposal")
        if not proposal or proposal.get("skill") != "CarryTo":
            return None
        plan = proposal["plan"]
        if len(plan) < 2 or plan[0] not in ("CarryTo(A)", "CarryTo(B)") \
                or plan[1] not in ("CarryTo(A)", "CarryTo(B)"):
            return None
        return plan[0][-2]+plan[1][-2]
    return None


def audit_plan(events, last, initial, required):
    if initial is None:
        return
    index, first = next((i, e) for i, e in enumerate(events)
                        if e["context"]["state"]["completed"] == "Pick")
    if first["issued_version"] != 2 or first["decision"]["target"] != initial[0]:
        raise ValueError("Original route was not issued at the confirmed lift")
    if last is None:
        if any("withdrawal" in e or "update" in e["context"] for e in events):
            raise ValueError("Free route contains a precedence update")
        return
    withdrawal = first.get("withdrawal")
    if not withdrawal or index+1 >= len(events):
        raise ValueError("Missing withdrawn plan or replacement")
    updated = events[index+1]
    expected = dict(visit_last=last, previous_plan=first["proposal"]["plan"], withdrawn_version=2)
    if (withdrawal["visit_last"] != last or withdrawal["step"] != 21
            or withdrawal["gate"] != {"allow": False, "reason": "stale_plan"}
            or updated["context"]["update"] != expected
            or updated["context"]["state"] != first["context"]["state"]
            or updated["issued_version"] != 3 or updated["first_executed_step"] != 22
            or updated["candidates"] != [f"CarryTo({required[0]})"]
            or any(e["context"].get("update") != expected for e in events[index+1:])):
        raise ValueError("Invalid order withdrawal or replacement evidence")


def first_anomaly(run):
    result = run["result"]
    found = []
    for row in run["checks"]:
        monitor = row["monitor"]
        if (monitor["step"] >= 21 and monitor["stage"] in ("carry", "lower", "hold")
                and monitor["verdict"] != "held"):
            found.append((monitor["step"], 0, dict(kind="monitor", **monitor)))
        if row["gate"] and not row["gate"]["allow"]:
            found.append((row["env_step"], 1, dict(kind="gate", env_step=row["env_step"],
                                                  intent=row["intent"], **row["gate"])))
    if found:
        return min(found, key=lambda x:(x[0], x[1]))[2]
    if result["end_reason"] != "plan_complete":
        return dict(kind="terminal", step=result["steps"], reason=result["end_reason"])
    return None


def case(layout, run, raw_line):
    physical(layout, run, layout["visit_last"])
    result, events = run["result"], run["planning"]
    for event in events:
        context = event["context"]
        if (event["planner_version"] != "global-xy-v1" or event["fallback"]
                or event["memory_version"] is not None or context["memory_refs"]
                or "hint" in context or context.get("retrieval", {}).get("injected")):
            raise ValueError("A planner, memory or hint differs from the baseline")
    initial = initial_order(events)
    final = result["route"]["order"]
    last = layout["visit_last"]
    required = "BA" if last == "A" else "AB" if last == "B" else final
    kind = "free" if last is None else "reordered" if initial != required else "reconfirmed"
    audit_plan(events, last, initial, required)
    visits = result["route"]["visits"]
    checkpoints = len(visits) >= 2 and all(v["matched_ids"] and v["reached"] for v in visits[:2])
    precedence = result["checks"].get("visit_last") if last else None
    gate = run["checks"][-1]["gate"] or {}
    dimensions = []
    if not checkpoints:
        dimensions.append("checkpoints")
    if last and precedence is not True:
        dimensions.append("precedence")
    if result["end_reason"] == "gate_blocked":
        dimensions.append("gate:"+str(gate.get("reason")))
    if not result["route"]["base_success"]:
        dimensions.append("physical_or_terminal")
    if not result["success"] and not dimensions:
        dimensions.append("route_score")
    return dict(raw_line=raw_line, task_id=layout["task_id"], key=layout["key"],
                instance=layout["instance"], task=layout["task"], seed=layout["seed"],
                start_id=layout["start_id"], goal_xy=layout["goal_xy"], visit_last=last,
                expected_revision=layout["expected_revision"], revision_kind=kind,
                prediction_matches=(None if layout["expected_revision"] is None
                                    else layout["expected_revision"] == kind),
                reset_xy=layout["reset_xy"], goal_xyz=layout["goal_xyz"],
                reset_global_order=layout["reset_global_order"],
                reset_estimates_m=layout["reset_estimates_m"], first_legs_m=layout["first_legs_m"],
                initial_order=initial, final_order=final, required_order=required,
                success=result["success"], base_success=result["route"]["base_success"],
                end_reason=result["end_reason"], steps=result["steps"],
                sim_seconds=result["sim_seconds"], wall_seconds=run["wall_seconds"],
                requests=len(events), planning_ms=sum(e["elapsed_ms"] for e in events),
                carry_xy_m=result["route"]["carry_xy_m"], final_error_m=result["final_error_m"],
                max_lift_m=result["max_lift_m"], checkpoint_compliant=checkpoints,
                declared_order=result["checks"]["declared_order"],
                physical_order=result["checks"]["physical_order"],
                visit_last_compliant=precedence,
                carried_in_air=result["checks"]["carried_in_air"],
                gate_reason=gate.get("reason"), failure_dimensions=dimensions,
                failed_checks=[k for k,v in result["checks"].items() if not v],
                first_anomaly=first_anomaly(run), final_check=run["checks"][-1])


def summarize(rows):
    successful = [r for r in rows if r["success"]]
    by_kind = {}
    for kind in sorted({r["revision_kind"] for r in rows}):
        group = [r for r in rows if r["revision_kind"] == kind]
        by_kind[kind] = dict(runs=len(group), successes=sum(r["success"] for r in group))
    return dict(runs=len(rows), successes=len(successful), base_successes=sum(r["base_success"] for r in rows),
                all_pass=len(successful) == len(rows), revision_kinds=by_kind,
                prediction_mismatches=sum(r["prediction_matches"] is False for r in rows),
                checkpoint_compliant=sum(r["checkpoint_compliant"] for r in rows),
                visit_last_compliant=sum(r["visit_last_compliant"] is True for r in rows),
                carried_in_air=sum(r["carried_in_air"] for r in rows),
                compliant_but_failed=sum(r["checkpoint_compliant"] and not r["success"] for r in rows),
                possible_slip_stops=sum(r["end_reason"] == "gate_blocked" and r["gate_reason"] == "possible_slip"
                                        for r in rows),
                endings=dict(Counter(r["end_reason"] for r in rows)),
                requests=sum(r["requests"] for r in rows), control_steps=sum(r["steps"] for r in rows),
                sim_seconds=sum(r["sim_seconds"] for r in rows),
                wall_seconds=sum(r["wall_seconds"] for r in rows),
                planning_ms=sum(r["planning_ms"] for r in rows),
                mean_carry_xy_m=mean([r["carry_xy_m"] for r in successful]) if successful else None,
                mean_final_error_m=mean([r["final_error_m"] for r in successful]) if successful else None)


def mixed_pairs(rows):
    pairs = []
    for spec in TASKS:
        group = [r for r in rows if r["key"] == spec["key"]]
        candidates = []
        for a, b in combinations(group, 2):
            if (a["success"] == b["success"] or a["final_order"] != b["final_order"]
                    or a["revision_kind"] != b["revision_kind"]):
                continue
            distance = dist(a["reset_xy"], b["reset_xy"])+dist(a["goal_xyz"][:2], b["goal_xyz"][:2])
            candidates.append((distance, a["instance"], b["instance"], a, b))
        if not candidates:
            continue
        distance, _, _, a, b = min(candidates, key=lambda x:x[:3])
        def endpoint(r):
            return dict(raw_line=r["raw_line"], seed=r["seed"], success=r["success"],
                        initial_order=r["initial_order"], final_order=r["final_order"],
                        first_anomaly=r["first_anomaly"], failed_checks=r["failed_checks"],
                        reset_xy=r["reset_xy"], goal_xyz=r["goal_xyz"], first_legs_m=r["first_legs_m"])
        pairs.append(dict(key=spec["key"], task_id=spec["task_id"], geometry_distance_m=distance,
                          selection="Nearest reset+goal XY pair with the same order/kind and different outcomes.",
                          a=endpoint(a), b=endpoint(b)))
    return pairs


def normalized(value):
    if isinstance(value, dict):
        return {k:normalized(v) for k,v in value.items() if k not in ("request_id", "elapsed_ms")}
    if isinstance(value, list):
        return [normalized(v) for v in value]
    return value


def repeat_check(original, repeated):
    fields = ("result", "trace", "actions", "decisions", "checks")
    physics_equal = all(original[k] == repeated[k] for k in fields)
    planning_equal = normalized(original["planning"]) == normalized(repeated["planning"])
    return dict(physics_equal=physics_equal, planning_equal=planning_equal,
                compared_fields=list(fields), planning_ignored=["request_id", "elapsed_ms", "wall_seconds"])


def grade(protocol, source, out):
    layouts = frozen(protocol)
    manifest = read(source/"manifest.json")
    receipt = read(source/"receipt.json")
    raw = source/"raw.jsonl.gz"
    if (receipt["manifest_sha256"] != digest(source/"manifest.json")
            or receipt["raw_sha256"] != digest(raw)
            or manifest["design_sha256"] != digest(protocol/"design.json")
            or manifest["layouts"] != layouts or receipt["instances"] != len(layouts)
            or manifest["repeats"] != receipt["repeats"]):
        raise ValueError("Changed or incomplete capability batch")
    archived = records(raw)
    cases, originals = [], []
    for i, layout in enumerate(layouts, 1):
        row = next(archived, None)
        if row is None or row.get("repeat") or row["layout"] != layout:
            raise ValueError("Missing, repeated or reordered baseline row")
        run = row["run"]
        originals.append(run)
        cases.append(case(layout, run, i))
    repeats = []
    for row in archived:
        if not row.get("repeat") or row["layout"] != layouts[0]:
            raise ValueError("Unexpected repeat row")
        repeats.append(repeat_check(originals[0], row["run"]))
    if len(repeats) != receipt["repeats"] or any(not r["physics_equal"] or not r["planning_equal"]
                                                 for r in repeats):
        raise ValueError("Deterministic repeat did not reproduce")
    groups = {spec["key"]:summarize([r for r in cases if r["key"] == spec["key"]]) for spec in TASKS}
    total = summarize(cases)
    total["all_pass_tasks"] = sum(v["all_pass"] for v in groups.values())
    matrix = [dict(task_id=spec["task_id"], key=spec["key"],
                   seeds=[r["seed"] for r in cases if r["key"] == spec["key"]],
                   outcomes=[r["success"] for r in cases if r["key"] == spec["key"]],
                   score=groups[spec["key"]]["successes"]) for spec in TASKS]
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out/"cases.jsonl", cases)
    write_json(out/"verification.json", dict(schema="fetch-capability-grade-v1",
               design_sha256=digest(protocol/"design.json"), source=receipt,
               grader_sha256=digest(Path(__file__)), cases_sha256=digest(out/"cases.jsonl"),
               evidence_complete=True, total=total, tasks=groups, matrix=matrix,
               mixed_pairs=mixed_pairs(cases), deterministic_repeats=repeats,
               note="Gate stop is not called a false interception without separate physical follow-up."))
    print(json.dumps(total, ensure_ascii=False, indent=2), flush=True)
    print({k:f'{v["successes"]}/{v["runs"]}' for k,v in groups.items()}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    grade(args.protocol, args.source, args.out)
