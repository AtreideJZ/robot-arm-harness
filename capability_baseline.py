"""3.7 freeze and collect ten capability tasks with distinct reset-only instances."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path
from time import perf_counter

import gymnasium as gym

import arm
from audit_intervention import run
from audit_online import read
from audit_planner import verify_dispatch
from audit_routes import BUDGET, digest
from demo import HERE, write_json
from harness.checkpoints import POINTS
from harness.dispatch import Planning
from harness.experience import fingerprint, identifier
from harness.planner import GlobalPlanner

SCHEMA = "fetch-capability-baseline-v1"
PER_TASK = {"pilot": 2, "train": 8}
RANGES = {"pilot": (7_700_000, 7_800_000), "train": (7_800_000, 8_300_000)}
PRIOR = HERE/"results/phase3-6-8-check"
PILOT = HERE/"results/phase3-7-pilot-design"
A, B = dict(POINTS).values()
XS = (1.28, 1.29, 1.30, 1.31, 1.32, 1.33)
MARGINS = (.002, .006, .010, .014)
TASKS = (
    dict(task_id=1, key="natural_hold", task="hold", kind="natural", visit_last=None),
    dict(task_id=2, key="natural_place", task="place", kind="natural", visit_last=None),
    dict(task_id=3, key="adjacent_AB", task="place", kind="adjacent", order="AB", visit_last=None),
    dict(task_id=4, key="adjacent_BA", task="place", kind="adjacent", order="BA", visit_last=None),
    dict(task_id=5, key="long_AB", task="place", kind="long", order="AB", visit_last=None),
    dict(task_id=6, key="long_BA", task="place", kind="long", order="BA", visit_last=None),
    dict(task_id=7, key="revise_place_A", task="place", kind="natural", visit_last="A"),
    dict(task_id=8, key="revise_place_B", task="place", kind="natural", visit_last="B"),
    dict(task_id=9, key="revise_hold_A", task="hold", kind="natural", visit_last="A"),
    dict(task_id=10, key="revise_hold_B", task="hold", kind="natural", visit_last="B"),
)
BY_KEY = {t["key"]: t for t in TASKS}


def contract(split):
    n = PER_TASK[split]
    files = ("capability_baseline.py", "capability_grade.py", "audit_intervention.py",
             "audit_planner.py", "audit_routes.py", "grade_holdout.py", "uv.lock")
    return json.loads(json.dumps(dict(schema=SCHEMA, split=split, instances_per_task=n, tasks=list(TASKS),
                revision_per_kind=n//2, seed_range=RANGES[split], max_steps=BUDGET,
                checkpoints_xy_m=POINTS, long_m=.30, adjacent_m=.27, min_first_saving_m=.04,
                goal_x=list(XS), reset_advantages_m=MARGINS, natural_min_travel_m=.10,
                directed_min_travel_m=.11, planner=GlobalPlanner.version, enforce=True,
                retry=False, fault=None, memory=None, runtime=fingerprint(),
                sampling="First eligible reset in task-id order; no outcomes, retries or substitutions.",
                revision_sampling="Half reset-predicted reorders and half reconfirmations per revision task.",
                primary="Physical route score per task; checkpoint compliance and terminal outcome separately.",
                costs="Control steps, simulated seconds, planning requests and wall seconds.",
                scope="Ten task definitions, distinct instances per cell; not repeated stochastic decisions.",
                sources={name:digest(HERE/name) for name in files}), allow_nan=False))


def prior_ids(split):
    verification = read(PRIOR/"verification.json")
    design_path = PRIOR/"design.json"
    if digest(design_path) != verification["design"]:
        raise ValueError("Prior exclusion design changed")
    design = read(design_path)
    ids = set(design["excluded"]) | {x["start_id"] for x in design["layouts"]}
    if len(ids) != 756 or design["runtime"] != fingerprint():
        raise ValueError("Prior starts or runtime changed")
    if split == "train":
        ids.update(x["start_id"] for x in frozen(PILOT))
        if len(ids) != 756 + 10*PER_TASK["pilot"]:
            raise ValueError("Pilot starts overlap the training exclusions")
    return ids


def estimates(start, goal):
    values = []
    for order in ("AB", "BA"):
        first, second = (A, B) if order == "AB" else (B, A)
        values.append(dist(start, first) + dist(first, second) + dist(second, goal))
    return dict(zip(("AB", "BA"), values, strict=True))


def global_order(start, goal):
    value = estimates(start, goal)
    return "BA" if value["BA"] < value["AB"] - 1e-9 else "AB"


def endpoint(start, order, index):
    far, near = (A, B) if order == "AB" else (B, A)
    x = XS[index % len(XS)]
    margin = MARGINS[(index//len(XS)) % len(MARGINS)]
    need = dist(start, far)-dist(start, near)+margin
    lo, hi = .601, .898
    for _ in range(42):
        y = (lo+hi)/2
        residual = dist((x, y), far)-dist((x, y), near)-need
        if (residual < 0) == (order == "AB"):
            lo = y
        else:
            hi = y
    goal = [x, (lo+hi)/2]
    if abs(dist(goal, far)-dist(goal, near)-need) > 1e-8 or dist(start, goal) < .11:
        return None
    return goal


def revision_kind(start, goal, visit_last):
    initial = global_order(start, goal)
    required = "BA" if visit_last == "A" else "AB"
    return "reconfirmed" if initial == required else "reordered"


def sample(split, excluded):
    n = PER_TASK[split]
    low, high = RANGES[split]
    counts, revisions = Counter(), {t["key"]:Counter() for t in TASKS if t["visit_last"]}
    layouts, seen = [], set(excluded)
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(low, high):
            obs, _ = env.reset(seed=seed)
            start_xyz, goal_xyz = obs["achieved_goal"], obs["desired_goal"]
            dz = goal_xyz[2]-start_xyz[2]
            task = "place" if abs(dz) <= .001 else "hold" if .10 <= dz <= .23 else None
            if task is None:
                continue
            start = start_xyz[:2].tolist()
            key = identifier(start)
            if key in seen:
                continue
            for spec in TASKS:
                group = spec["key"]
                if counts[group] >= n or spec["task"] != task:
                    continue
                kind = spec["kind"]
                goal = None
                expected = None
                if kind in ("adjacent", "long"):
                    da, db = dist(start, A), dist(start, B)
                    far = max(da, db)
                    order = "AB" if da > db else "BA"
                    band = "long" if far >= .30 else "adjacent" if far >= .27 else None
                    if (order != spec["order"] or band != kind or abs(da-db) < .04
                            or counts[group] >= n):
                        continue
                    goal = endpoint(start, order, counts[group])
                    if goal is None:
                        continue
                else:
                    if dist(start, goal_xyz[:2]) < .10:
                        continue
                    if spec["visit_last"]:
                        expected = revision_kind(start, goal_xyz[:2], spec["visit_last"])
                        if revisions[group][expected] >= n//2:
                            continue
                actual_goal = goal or goal_xyz[:2].tolist()
                route_estimates = estimates(start, actual_goal)
                if kind in ("adjacent", "long") and global_order(start, actual_goal) != spec["order"]:
                    raise AssertionError("Directed endpoint does not select the farther checkpoint")
                index = counts[group]
                layouts.append(dict(task_id=spec["task_id"], key=group, instance=index,
                                    task=task, seed=seed, goal_xy=goal, visit_last=spec["visit_last"],
                                    expected_revision=expected, reset_xy=start, start_id=key,
                                    goal_xyz=[*actual_goal, float(goal_xyz[2])],
                                    reset_global_order=global_order(start, actual_goal),
                                    reset_estimates_m=route_estimates,
                                    first_legs_m=dict(A=dist(start, A), B=dist(start, B))))
                seen.add(key)
                counts[group] += 1
                if expected:
                    revisions[group][expected] += 1
                break
            if all(counts[t["key"]] == n for t in TASKS):
                return layouts
    raise ValueError(f"Insufficient reset geometry for {split}: {counts}")


def validate(split, layouts, excluded):
    n = PER_TASK[split]
    low, high = RANGES[split]
    if len(layouts) != 10*n:
        raise ValueError("Wrong instance count")
    ids = [x["start_id"] for x in layouts]
    if len(set(ids)) != len(ids) or set(ids) & set(excluded):
        raise ValueError("Repeated or previously observed start")
    if len({x["seed"] for x in layouts}) != len(layouts):
        raise ValueError("Repeated seed")
    for spec in TASKS:
        rows = [x for x in layouts if x["key"] == spec["key"]]
        if len(rows) != n or [x["instance"] for x in rows] != list(range(n)):
            raise ValueError("Missing or reordered task instances")
        if spec["visit_last"]:
            kinds = Counter(x["expected_revision"] for x in rows)
            if kinds != Counter(reconfirmed=n//2, reordered=n//2):
                raise ValueError("Revision strata changed")
        for x in rows:
            if (not low <= x["seed"] < high or x["task"] != spec["task"]
                    or x["task_id"] != spec["task_id"] or x["visit_last"] != spec["visit_last"]
                    or x["start_id"] != identifier(x["reset_xy"])):
                raise ValueError("Layout contract mismatch")
            start, goal = x["reset_xy"], x["goal_xyz"][:2]
            if (x["goal_xy"] is not None and x["goal_xy"] != goal) or x["goal_xyz"][2] <= 0:
                raise ValueError("Goal changed")
            if estimates(start, goal) != x["reset_estimates_m"]:
                raise ValueError("Reset estimates changed")
            if global_order(start, goal) != x["reset_global_order"]:
                raise ValueError("Predicted order changed")
            if spec["kind"] in ("adjacent", "long"):
                if x["goal_xy"] != endpoint(start, spec["order"], x["instance"]):
                    raise ValueError("Directed endpoint changed")
            elif dist(start, goal) < .10:
                raise ValueError("Natural task is below the travel envelope")
            if spec["visit_last"] and revision_kind(start, goal, spec["visit_last"]) != x["expected_revision"]:
                raise ValueError("Revision prediction changed")
    return layouts


def freeze(split, out):
    excluded = prior_ids(split)
    layouts = validate(split, sample(split, excluded), excluded)
    out.mkdir(parents=True, exist_ok=False)
    design = out/"design.json"
    write_json(design, dict(created=datetime.now().astimezone().isoformat(),
                            contract=contract(split), excluded=sorted(excluded), layouts=layouts))
    write_json(out/"receipt.json", dict(design_sha256=digest(design), instances=len(layouts)))
    print(split, len(layouts), "frozen instances", Counter(x["key"] for x in layouts), flush=True)


def frozen(folder):
    design_path = folder/"design.json"
    design = read(design_path)
    split = design["contract"]["split"]
    if (read(folder/"receipt.json")["design_sha256"] != digest(design_path)
            or design["contract"] != contract(split)):
        raise ValueError("Frozen sampling or runtime contract changed")
    return validate(split, design["layouts"], prior_ids(split))


def execute(task, seed, goal_xy=None, visit_last=None):
    planning = Planning(GlobalPlanner())
    started = perf_counter()
    record = run(task, seed, goal_xy=goal_xy, online=True, enforce=True,
                 max_steps=BUDGET, planning=planning, visit_last=visit_last)
    elapsed = perf_counter()-started
    verify_dispatch(record, planning.events)
    return dict(record, planning=planning.events, wall_seconds=elapsed)


def episode(layout):
    record = execute(layout["task"], layout["seed"], layout["goal_xy"], layout["visit_last"])
    first = record["trace"][0]
    if first["block"][:2] != layout["reset_xy"] or first["goal"] != layout["goal_xyz"]:
        raise AssertionError("Reset or goal differs from the frozen layout")
    return record


def collect(protocol, out):
    layouts = frozen(protocol)
    split = read(protocol/"design.json")["contract"]["split"]
    repeats = int(split == "pilot")
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/"manifest.json"
    write_json(manifest, dict(created=datetime.now().astimezone().isoformat(), split=split,
                              design_sha256=digest(protocol/"design.json"), layouts=layouts,
                              collector_sha256=digest(Path(__file__)), repeats=repeats))
    raw = out/"raw.jsonl.gz"
    with gzip.open(raw, "xt", encoding="utf-8", compresslevel=3) as stream:
        for i, layout in enumerate(layouts, 1):
            stream.write(json.dumps(dict(layout=layout, run=episode(layout)), allow_nan=False)+"\n")
            print(i, layout["key"], layout["seed"], flush=True)
        if repeats:
            stream.write(json.dumps(dict(layout=layouts[0], run=episode(layouts[0]), repeat=True),
                                     allow_nan=False)+"\n")
    write_json(out/"receipt.json", dict(manifest_sha256=digest(manifest), raw_sha256=digest(raw),
                                       instances=len(layouts), repeats=repeats))
    print(out, len(layouts), "instances and", repeats, "repeat", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--collect", type=Path)
    parser.add_argument("--split", choices=tuple(PER_TASK), default="train")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.freeze:
        freeze(args.split, args.out)
    else:
        collect(args.collect, args.out)
