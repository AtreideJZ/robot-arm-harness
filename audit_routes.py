"""Run both fixed orders from identical Fetch resets. Never choose using the outcome."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import gzip
from hashlib import sha256
from importlib.metadata import version
import json
from math import dist, isclose
from pathlib import Path
from statistics import mean
import sys

import arm
from audit_intervention import run
from audit_planner import verify_dispatch
from demo import HERE, write_json, write_jsonl
from harness.checkpoints import ORDERS, POINTS, RADIUS_M, CheckpointTask
from harness.checks import Limits
from harness.contracts import TaskSpec
from harness.dispatch import Planning
from harness.planner import FixedOrderPlanner
from harness.route_score import score_route
from harness.skills import STEPS

LAYOUTS = HERE / "results/phase2-review/orders.json"
BUDGET = 80


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def protocol():
    sources = [Path(__file__).resolve(), HERE/"audit_intervention.py", HERE/"audit_planner.py",
               HERE/"demo.py", HERE/"arm.py", HERE/"uv.lock", LAYOUTS,
               *sorted((HERE/"harness").glob("*.py"))]
    return dict(env=arm.ENV_ID, max_steps=BUDGET, steps=STEPS, limits=asdict(Limits()),
                checkpoints_xy_m=dict(POINTS), radius_m=RADIUS_M, last_samples=2,
                metric="sum of XY block distances from lift to last carry, both successful only",
                planner=FixedOrderPlanner.version, enforce=True, retry=False, fault=None,
                python=sys.version.split()[0],
                versions={k: version(k) for k in ("gymnasium", "gymnasium-robotics", "mujoco", "numpy")},
                sha256={p.relative_to(HERE).as_posix(): digest(p) for p in sources})


def measure(task, seed, order, *, goal_xy=None):
    planning = Planning(FixedOrderPlanner(order))
    record = run(task, seed, enforce=True, max_steps=BUDGET, order=order, planning=planning,
                 goal_xy=goal_xy)
    record["planning"] = planning.events
    verify_dispatch(record, planning.events)
    result, trace = record["result"], record["trace"]
    initial = trace[0]
    spec = CheckpointTask.from_task(TaskSpec(task, tuple(initial["goal"]), initial["block"][2], BUDGET))
    for row, action, check in zip(trace[1:], record["actions"], record["checks"][:-1], strict=True):
        if (not check["gate"]["allow"] or action["requested_action"] != row["action"]
                or action.get("target_id") != row.get("target_id")
                or row["block"] != row["observation"][3:6] or row["goal"] != initial["goal"]):
            raise AssertionError("Unexpected intervention, goal change or observation mismatch")
    base = arm.evaluate(task, trace, result["end_reason"])
    verified = score_route(spec, order, trace, base)
    if any(result[k] != v for k, v in verified.items()):
        raise AssertionError("Score did not reproduce")
    if result["success"]:
        if ([e["context"]["state"]["obs"]["step"] for e in planning.events] != [0, 21, 34, 47, 60]
                or [e["arrival"]["target"] for e in planning.events if "arrival" in e] != [*order, "goal"]
                or any(not e["arrival"]["confirmed"] for e in planning.events[1:4])
                or result["steps"] != (75 if task == "place" else 65)):
            raise AssertionError("Unexpected skill boundaries")
        # Negative controls use the same trajectory. Keep these out of the run count.
        reversed_score = score_route(spec, order[::-1], trace, base)
        direct = [dict(r, target_id="goal") if r["stage"] == "carry" else r for r in trace]
        missing = score_route(spec, order, direct, base)
        if (reversed_score["success"] or reversed_score["checks"]["physical_order"]
                or missing["success"] or missing["checks"]["declared_order"]):
            raise AssertionError("Scoring accepted a swapped order or absent target IDs")
    return record


def winner(ab, ba):
    if isclose(ab, ba, rel_tol=0., abs_tol=1e-9):
        return "tie"
    return "AB" if ab < ba else "BA"


def compare(layout, *, goal_xy=None):
    task, seed = layout["task"], layout["seed"]
    runs = {order: measure(task, seed, order, goal_xy=goal_xy) for order in ORDERS}
    ab, ba = runs["AB"], runs["BA"]
    if (ab["trace"][:22] != ba["trace"][:22] or ab["actions"][:21] != ba["actions"][:21]
            or len(ab["actions"]) < 21):
        raise AssertionError("Mismatched reset or pick prefix")
    start, goal = ab["trace"][21]["block"][:2], ab["trace"][0]["goal"][:2]
    if start != layout["start"] or goal != layout["goal"]:
        raise AssertionError("Layout differs from the geometric baseline")
    distances = {}
    case = dict(task=task, seed=seed, prefix_steps=21, source_line=layout["line"])
    for order, record in runs.items():
        a, b = (dict(POINTS)[k] for k in order)
        geometric = dist(start, a) + dist(a, b) + dist(b, goal)
        if not isclose(geometric, layout[order+"_m"], rel_tol=0., abs_tol=1e-12):
            raise AssertionError("Geometry drift")
        result = record["result"]
        route = result["route"]
        distances[order] = route["carry_xy_m"]
        case[order] = dict(success=result["success"], reason=result["end_reason"], steps=result["steps"],
                           path_m=route["carry_xy_m"], geometry_m=geometric,
                           final_error_m=result["final_error_m"],
                           failed_checks=[k for k, v in result["checks"].items() if not v],
                           max_arrival_error_m=max((e for visit in route["visits"]
                                                   for e in visit["errors_m"]), default=None))
    passed = [o for o in ORDERS if case[o]["success"]]
    case["outcome"] = "both" if len(passed) == 2 else (passed[0]+"_only" if passed else "neither")
    case["predicted"] = winner(case["AB"]["geometry_m"], case["BA"]["geometry_m"])
    case["shorter"] = winner(distances["AB"], distances["BA"]) if len(passed) == 2 else None
    return dict(case=case, **runs)


def summarize(rows):
    both = [r for r in rows if r["outcome"] == "both"]
    wins = [r for r in both if r["predicted"] != "tie"]
    costs = {}
    if wins:
        for strategy in (*ORDERS, "predicted"):
            costs[strategy] = mean(r[r["predicted"] if strategy == "predicted" else strategy]["path_m"]
                                   for r in wins)
    successful = [r[o] for r in rows for o in ORDERS if r[o]["success"]]
    return dict(layouts=len(rows), runs=2*len(rows), successes=len(successful),
                outcomes={group: sum(r["outcome"] == group for r in rows)
                          for group in ("both", "AB_only", "BA_only", "neither")},
                shorter=dict(Counter(r["shorter"] for r in both)),
                geometric_comparable=len(wins), geometric_matches=sum(
                    r["predicted"] == r["shorter"] for r in wins),
                mean_path_m_on_comparable_pairs=costs,
                wrong_order_rejected=len(successful), missing_ids_rejected=len(successful),
                max_arrival_error_m=max((r["max_arrival_error_m"] for r in successful), default=None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--calibrate", action="store_true", help="Two development layouts")
    mode.add_argument("--calibration", type=Path, help="Freeze an earlier calibration for all 14 layouts")
    args = parser.parse_args()
    out = args.out
    spec = json.loads(json.dumps(protocol()))
    layouts = json.loads(LAYOUTS.read_text(encoding="utf8"))["examples"]
    if len({(x["task"], x["seed"]) for x in layouts}) != len(layouts) or len(layouts) != 14:
        raise ValueError("Expected the 14 development layouts")
    reference = None
    if args.calibrate:
        layouts = [x for x in layouts if x["seed"] == arm.SEEDS[x["task"]]]
    else:
        prior = args.calibration / "manifest.json"
        frozen = json.loads(prior.read_text(encoding="utf8"))
        review = json.loads((args.calibration / "verification.json").read_text(encoding="utf8"))
        if (not frozen["calibrate"] or spec != frozen["protocol"] or review["runs"] != 4
                or review["successes"] != 4 or review["max_arrival_error_m"] > RADIUS_M):
            raise ValueError("Check the pilot results or recalibrate changed code in a new directory")
        reference = digest(prior)
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"manifest.json", dict(start=datetime.now().astimezone().isoformat(), cli=sys.argv[1:],
               protocol=spec, calibrate=args.calibrate, calibration_manifest_sha256=reference,
               layouts=[[r["task"], r["seed"]] for r in layouts]))
    rows = []
    with gzip.open(out/"raw.jsonl.gz", "xt", encoding="utf8") as raw:
        for layout in layouts:
            pair = compare(layout)
            case = pair["case"]
            raw.write(json.dumps(pair, allow_nan=False) + "\n")
            rows.append(case)
            print(case["task"], case["seed"], case["outcome"], case["shorter"], flush=True)
    write_jsonl(out/"cases.jsonl", rows)
    summary = summarize(rows)
    summary["raw_sha256"] = digest(out/"raw.jsonl.gz")
    write_json(out/"verification.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
