"""3.2.1. Freeze predictions from lift-only probes, then run both orders for each goal."""
import argparse
from datetime import datetime
import gzip
from math import dist
import json
from pathlib import Path
from statistics import mean
import sys

import gymnasium as gym

import arm
from audit_intervention import run
import audit_routes as routes
from demo import write_json, write_jsonl
from harness.checkpoints import POINTS, ORDERS
from harness.dispatch import Planning
from harness.planner import FixedOrderPlanner

SEEDS = range(1000, 1900)
GAP_BANDS = ((.02, .05), (.09, .12))
# Weak, medium and strong preference for leaving the nearer point until last.
# The middle endpoint is shared by two different starts in each task/direction.
GOAL_X = 1.38
GOAL_Y = {"A": (.737, .696, .630), "B": (.751, .800, .890)}
POINT = dict(POINTS)


def predictions(start, goal):
    """Both strategies have the same XY inputs. Only the complete path uses the goal."""
    first = {o: dist(start, POINT[o[0]]) for o in ORDERS}
    last = {o: dist(POINT[o[1]], goal) for o in ORDERS}
    paths = {o: first[o] + dist(POINT["A"], POINT["B"]) + last[o] for o in ORDERS}
    return dict(first_m=first, last_m=last, AB_m=paths["AB"], BA_m=paths["BA"],
                nearest=routes.winner(first["AB"], first["BA"]),
                predicted=routes.winner(paths["AB"], paths["BA"]))


def select_seeds():
    """Screen reset observations only, taking the first seed in each of eight cells."""
    selected = {}
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in SEEDS:
            obs, _ = env.reset(seed=seed)
            block, goal = obs["achieved_goal"], obs["desired_goal"]
            dz = goal[2] - block[2]
            task = "place" if abs(dz) < .001 else "hold" if .10 <= dz <= .23 else None
            a, b = (dist(block[:2], xy) for _, xy in POINTS)
            if task and block[0] < 1.27 and min(a, b) > .065:
                for band, (low, high) in enumerate(GAP_BANDS):
                    if low < abs(a-b) < high:
                        key = task, ("A" if a < b else "B"), band
                        selected.setdefault(key, seed)
            if len(selected) == 8:
                return selected
    raise ValueError("Insufficient reset layouts for the frozen design")


class LiftOnly:
    """No transport is executed in the prediction stage."""
    def propose(self, ctx):
        if ctx.state.completed is None:
            return FixedOrderPlanner("AB").propose(ctx)
        return ctx.propose("Stop")


def probe(task, seed, goal):
    planning = Planning(LiftOnly())
    rec = run(task, seed, enforce=True, planning=planning, order="AB",
              max_steps=routes.BUDGET, goal_xy=goal)
    ctx = planning.events[-1]["context"]
    if (rec["result"]["end_reason"] != "planner_stop" or len(rec["actions"]) != 21
            or ctx["check"]["verdict"] != "held" or ctx["state"]["obs"]["step"] != 21):
        raise AssertionError("Lift-only probe did not stop with fresh evidence")
    rec["planning"] = planning.events
    return rec


def protocol():
    spec = routes.protocol()
    spec["sha256"][Path(__file__).name] = routes.digest(Path(__file__))
    spec.update(reset_range=[SEEDS.start, SEEDS.stop], bands_m=GAP_BANDS,
                goal_x_m=GOAL_X, goal_y_m=GOAL_Y, min_margin_m=.015, tie_tolerance_m=1e-9)
    return json.loads(json.dumps(spec))


def physical(record, end):
    # Changing goal Y changes goal-dependent fields even when physics is identical.
    return (record["actions"][:end], [
        (r["step"], r["stage"], r["observation"], r["fingers"], r["table"])
        for r in record["trace"][:end+1]])


def freeze(out):
    selected = select_seeds()
    out.mkdir(parents=True, exist_ok=False)
    layouts = []
    with gzip.open(out/"prefixes.jsonl.gz", "xt", encoding="utf8") as archive:
        for task in ("place", "hold"):
            for near in ("A", "B"):
                for band in range(2):
                    seed = selected[task, near, band]
                    first = None
                    for kind, level in (("conflict", band+1), ("control", band)):
                        goal = [GOAL_X, GOAL_Y[near][level]]
                        rec = probe(task, seed, goal)
                        obs = rec["planning"][-1]["context"]["state"]["obs"]
                        start = list(obs["block_xyz_m"][:2])
                        forecast = predictions(start, goal)
                        expected = forecast["nearest"]
                        if kind == "conflict":
                            expected = expected[::-1]
                        if (forecast["nearest"][0] != near
                                or forecast["predicted"] != expected
                                or abs(forecast["AB_m"]-forecast["BA_m"]) < .015):
                            raise AssertionError("Geometry does not meet the design")
                        if first is not None and physical(first, 21) != physical(rec, 21):
                            raise AssertionError("Goal changed the pick")
                        first = rec
                        layouts.append(dict(line=len(layouts)+1, task=task, seed=seed, group=kind,
                                            band=band, start=start, goal=goal, goal_z_m=obs["goal_xyz_m"][2],
                                            **forecast))
                        archive.write(json.dumps(rec, allow_nan=False)+"\n")
    write_json(out/"predictions.json", layouts)
    write_json(out/"manifest.json", dict(
        frozen=datetime.now().astimezone().isoformat(), cli=sys.argv[1:], protocol=protocol(),
        layouts=len(layouts), physical_steps_per_probe=21, transport_actions=0,
        predictions_sha256=routes.digest(out/"predictions.json"),
        prefixes_sha256=routes.digest(out/"prefixes.jsonl.gz")))
    for row in layouts:
        print(row["task"], row["seed"], row["group"], row["goal"], row["nearest"], row["predicted"],
              round(abs(row["AB_m"]-row["BA_m"])*100, 2), "cm")


def strategy_stats(rows):
    eligible = [r for r in rows if r["outcome"] == "both"]
    result = dict(layouts=len(rows), comparable=len(eligible),
                  ties=sum(r["shorter"] == "tie" for r in eligible))
    for name in ("nearest", "predicted"):
        result[name] = dict(
            successful_selections=sum(r[r[name]]["success"] for r in rows),
            shorter_count=sum(r[name] == r["shorter"] for r in eligible),
            mean_m=mean(r[r[name]]["path_m"] for r in eligible) if eligible else None)
    if eligible:
        gaps = [r[r["nearest"]]["path_m"] - r[r["predicted"]]["path_m"] for r in eligible]
        result.update(mean_saved_m=mean(gaps), min_saved_m=min(gaps), max_saved_m=max(gaps),
                      relative_saving=mean(gaps)/result["nearest"]["mean_m"])
    return result


def evaluate(layout, probe_record):
    pair = routes.compare(layout, goal_xy=layout["goal"])
    case = pair["case"]
    if case["predicted"] != layout["predicted"]:
        raise AssertionError("Geometry no longer matches the frozen predictions")
    case.update({k: layout[k] for k in ("group", "band", "start", "goal", "goal_z_m", "nearest",
                                        "first_m", "last_m")})
    for order in ORDERS:
        record = pair[order]
        trace = record["trace"]
        if (trace[:22] != probe_record["trace"] or record["actions"][:21] != probe_record["actions"]
                or trace[0]["goal"] != [*case["goal"], case["goal_z_m"]]):
            raise AssertionError("Run does not match the frozen public input and physical prefix")
        if record["result"]["success"]:
            case[order]["legs_m"] = [
                sum(dist(trace[i-1]["block"][:2], trace[i]["block"][:2]) for i in range(s, s+13))
                for s in (22, 35, 48)]
    return pair


def sweep(source, out):
    frozen = json.loads((source/"manifest.json").read_text(encoding="utf8"))
    if (frozen["protocol"] != protocol()
            or routes.digest(source/"predictions.json") != frozen["predictions_sha256"]
            or routes.digest(source/"prefixes.jsonl.gz") != frozen["prefixes_sha256"]):
        raise ValueError("Protocol or inputs changed. Freeze a new set before executing.")
    layouts = json.loads((source/"predictions.json").read_text(encoding="utf8"))
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"manifest.json", dict(
        start=datetime.now().astimezone().isoformat(), cli=sys.argv[1:],
        source_manifest_sha256=routes.digest(source/"manifest.json"), **frozen["protocol"]))
    rows, pairs = [], []
    with gzip.open(source/"prefixes.jsonl.gz", "rt", encoding="utf8") as prefixes, \
            gzip.open(out/"raw.jsonl.gz", "xt", encoding="utf8") as raw:
        for layout, line in zip(layouts, prefixes, strict=True):
            pair = evaluate(layout, json.loads(line))
            case = pair["case"]
            if case["group"] == "conflict":
                sibling = pair
            else:
                other = sibling["case"]
                if (case["task"], case["seed"]) != (other["task"], other["seed"]):
                    raise AssertionError("Unpaired reset")
                matched = {}
                for order in ORDERS:
                    end = min(47, case[order]["steps"], other[order]["steps"])
                    if physical(pair[order], end) != physical(sibling[order], end):
                        raise AssertionError("Physical differences before departing the second checkpoint")
                    matched[order] = end
                keys = (case["shorter"], other["shorter"])
                comparable = all(k in ORDERS for k in keys)
                pairs.append(dict(task=case["task"], seed=case["seed"], same_prefix=matched,
                                  control=keys[0], conflict=keys[1], comparable=comparable,
                                  flipped=comparable and keys[0] != keys[1]))
            rows.append(case)
            raw.write(json.dumps(pair, allow_nan=False)+"\n")
            print(case["task"], case["seed"], case["group"], case["outcome"], case["shorter"], flush=True)
    summary = routes.summarize(rows)
    summary.update(raw_sha256=routes.digest(out/"raw.jsonl.gz"), pairs=len(pairs),
                   comparable_pairs=sum(p["comparable"] for p in pairs),
                   flipped_pairs=sum(p["flipped"] for p in pairs),
                   strategies={kind: strategy_stats([r for r in rows if kind in ("all", r["group"])])
                               for kind in ("conflict", "control", "all")})
    write_jsonl(out/"cases.jsonl", rows)
    write_json(out/"pairs.json", pairs)
    write_json(out/"verification.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--run", type=Path, help="Use a frozen directory")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.freeze:
        freeze(args.out)
    else:
        sweep(args.run, args.out)
