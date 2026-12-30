"""3.3. Freeze reset-only splits, then collect free choices and physical alternatives."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym

import arm
from audit_intervention import run
from audit_online import read
from audit_planner import verify_dispatch
from audit_routes import BUDGET, digest, measure
from demo import HERE, write_json
from harness.checkpoints import POINTS
from harness.dispatch import Planning
from harness.experience import (MAX_DETOUR_M, MIN_FIRST_SAVING_M, MIN_HITS, MIN_RESCUES, MIN_SHARE,
                                SCHEMA, THRESHOLDS_MM, fingerprint, identifier)
from harness.planner import GlobalPlanner

# The 3.2.3 archive is exploratory only. Sample by public reset geometry, before any pick.
SPLITS = {"train": (20000, 220000, 48, 24), "dev": (220000, 420000, 24, 12)}
GOAL_X = (1.22, 1.25, 1.28, 1.31, 1.34, 1.36)
MARGINS = (.002, .006, .010, .014)
A, B = dict(POINTS).values()


def design():
    return json.loads(json.dumps(dict(
        schema=SCHEMA, splits=SPLITS, natural_per_task=8, long_m=.300, adjacent_m=.270,
        goal_x=GOAL_X, reset_advantages_m=MARGINS, max_steps=BUDGET, checkpoints=POINTS,
        sample="first valid resets in each stratum, bisection for XY in the two targeted strata",
        ranking="prefer shorter first leg only for near-tie place at the confirmed free choice",
        max_detour_m=MAX_DETOUR_M, min_first_saving_m=MIN_FIRST_SAVING_M,
        threshold_mm=THRESHOLDS_MM, min_hits=MIN_HITS, min_rescues=MIN_RESCUES,
        min_rescue_share=MIN_SHARE, max_harm=0, max_unresolved=0,
        selection="most rescues, fewest both-pass switches, largest threshold, else abstain",
        dev_modes=["empty", "neutral", "candidate"], if_no_support="do not inject",
        decision="development evidence only, keep global default, no independent acceptance",
        contract=fingerprint(), sampler_sha256=digest(Path(__file__)),
        references={name:digest(HERE/name) for name in
                    ("audit_routes.py", "audit_planner.py", "audit_intervention.py")})))


def near_goal(start, i):
    """Vary the endpoint, giving A first a small total-distance advantage at reset."""
    x = GOAL_X[i % len(GOAL_X)]
    margin = MARGINS[(i // len(GOAL_X)) % len(MARGINS)]
    required = dist(start, A) - dist(start, B) + margin
    lo, hi = .601, .898
    for _ in range(42):
        y = (lo+hi)/2
        if dist((x, y), A)-dist((x, y), B) < required:
            lo = y
        else:
            hi = y
    goal = [x, (lo+hi)/2]
    if abs(dist(goal, A)-dist(goal, B)-required) > 1e-8 or dist(start, goal) < .11:
        return None
    return goal


def sample(env, label):
    low, high, n_long, n_adjacent = SPLITS[label]
    limits = dict(long=n_long, adjacent=n_adjacent, natural_place=8, natural_hold=8)
    counts, layouts = Counter(), []
    for seed in range(low, high):
        obs, _ = env.reset(seed=seed)
        s, g = obs["achieved_goal"], obs["desired_goal"]
        delta = g[2]-s[2]
        task = "place" if abs(delta) <= .001 else "hold" if .10 <= delta <= .23 else None
        if not task:
            continue
        start = s[:2].tolist()
        band, goal = "natural_"+task, None
        # Natural controls are taken first, without screening for any route property.
        if counts[band] == 8 or dist(start, g[:2]) < .10:
            d = dist(start, A)
            if task != "place" or d < .270 or d-dist(start, B) < .04:
                continue
            band = "long" if d >= .300 else "adjacent"
            if counts[band] >= limits[band]:
                continue
            goal = near_goal(start, counts[band])
            if goal is None:
                continue
        counts[band] += 1
        layouts.append(dict(task=task, seed=seed, goal_xy=goal, stratum=band, reset_xy=start,
                            start_id=identifier(start)))
        if counts == limits:
            print(label, dict(counts), "last seed", seed, flush=True)
            return layouts
    raise ValueError(f"Insufficient resets in {label}: {counts}")


def freeze(out):
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        splits = {name:sample(env, name) for name in SPLITS}
    ids = [layout["start_id"] for batch in splits.values() for layout in batch]
    if len(ids) != len(set(ids)):
        raise ValueError("Repeated starts across splits")
    out.mkdir(parents=True, exist_ok=False)
    doc = dict(created=datetime.now().astimezone().isoformat(), design=design(), splits=splits)
    write_json(out/"protocol.json", doc)
    write_json(out/"receipt.json", dict(sha256=digest(out/"protocol.json")))


def frozen(folder):
    manifest = read(folder/"protocol.json")
    if (read(folder/"receipt.json")["sha256"] != digest(folder/"protocol.json")
            or manifest["design"] != design()):
        raise ValueError("Sampling or runtime contract changed")
    return manifest["splits"]


def online(layout, memory=None, last=None):
    planning = Planning(GlobalPlanner(), memory=memory)
    r = run(layout["task"], layout["seed"], goal_xy=layout["goal_xy"], online=True, enforce=True,
            max_steps=BUDGET, planning=planning, visit_last=last)
    if r["trace"][0]["block"][:2] != layout["reset_xy"]:
        raise AssertionError("Reset changed")
    verify_dispatch(r, planning.events)
    return dict(r, planning=planning.events)


def collect(protocol, out):
    layouts = frozen(protocol)["train"]
    out.mkdir(parents=True, exist_ok=False)
    archive = out/"raw.jsonl.gz"
    with gzip.open(archive, "xt", encoding="utf8", compresslevel=3) as stream:
        for i, layout in enumerate(layouts, 1):
            free = online(layout)
            order = free["result"]["route"]["order"]
            if order is None:
                raise AssertionError("No free choice, cannot collect a route pair")
            other = measure(layout["task"], layout["seed"], order[::-1], goal_xy=layout["goal_xy"])
            if free["trace"][:22] != other["trace"][:22] or free["actions"][:21] != other["actions"][:21]:
                raise AssertionError("Different lift prefixes")
            stream.write(json.dumps(dict(layout=layout, free=free, alternative=other), allow_nan=False)+"\n")
            if i % 16 == 0:
                print(i, "pairs", flush=True)
    write_json(out/"receipt.json", dict(protocol_sha256=digest(protocol/"protocol.json"),
               raw_sha256=digest(archive), pairs=len(layouts)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--collect", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.freeze:
        freeze(args.out)
    else:
        collect(args.collect, args.out)
