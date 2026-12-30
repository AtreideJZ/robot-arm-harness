"""3.8 freeze paired validation/test instances and collect the selected monitor."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym

import arm
from audit_online import read
from audit_routes import digest
from capability_baseline import (A, B, TASKS, endpoint, estimates, frozen as frozen_train,
                                 global_order, revision_kind)
from demo import HERE, write_json
from evolution_monitor import execute_layout
from harness.experience import fingerprint, identifier

RANGES = {"validation": (8_300_000, 8_800_000), "test": (8_800_000, 9_300_000)}
VALIDATION = HERE/"results/phase3-8-validation-design"


def contract(split, candidate):
    return dict(schema="fetch-monitor-paired-splits-v1", split=split, instances_per_task=8,
                tasks=list(TASKS), revision_per_kind=4, seed_range=RANGES[split], max_steps=80,
                candidate_sha256=digest(candidate), runtime=fingerprint(),
                sampling="First eligible reset in task-id order; no outcomes, retries or substitutions.",
                sources={name:digest(HERE/name) for name in
                         ("evolution_suite.py", "evolution_monitor.py", "evolution_grade.py",
                          "capability_baseline.py", "capability_grade.py", "uv.lock")})


def history(split):
    design_path = HERE/"results/phase3-7-design/design.json"
    design = read(design_path)
    if digest(design_path) != read(HERE/"results/phase3-7-grade/verification.json")["design_sha256"]:
        raise ValueError("Changed training design")
    ids = set(design["excluded"]) | {x["start_id"] for x in design["layouts"]}
    if len(ids) != 856:
        raise ValueError("Missing historical or training starts")
    if split == "test":
        ids.update(x["start_id"] for x in frozen(VALIDATION, VALIDATION/"candidate.json"))
        if len(ids) != 936:
            raise ValueError("Missing validation starts")
    return ids


def sample(split, excluded):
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
                if counts[group] >= 8 or spec["task"] != task:
                    continue
                kind = spec["kind"]
                goal = expected = None
                if kind in ("adjacent", "long"):
                    da, db = dist(start, A), dist(start, B)
                    far = max(da, db)
                    order = "AB" if da > db else "BA"
                    band = "long" if far >= .30 else "adjacent" if far >= .27 else None
                    if order != spec["order"] or band != kind or abs(da-db) < .04:
                        continue
                    goal = endpoint(start, order, counts[group])
                    if goal is None:
                        continue
                else:
                    if dist(start, goal_xyz[:2]) < .10:
                        continue
                    if spec["visit_last"]:
                        expected = revision_kind(start, goal_xyz[:2], spec["visit_last"])
                        if revisions[group][expected] >= 4:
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
            if all(counts[t["key"]] == 8 for t in TASKS):
                return layouts
    raise ValueError(f"Insufficient reset geometry for {split}: {counts}")


def validate(split, layouts, excluded):
    low, high = RANGES[split]
    if len(layouts) != 80 or len({x["start_id"] for x in layouts}) != 80:
        raise ValueError("Wrong or repeated instances")
    ids = {x["start_id"] for x in layouts}
    if ids & set(excluded) or len({x["seed"] for x in layouts}) != 80:
        raise ValueError("Previously observed start or seed")
    for spec in TASKS:
        rows = [x for x in layouts if x["key"] == spec["key"]]
        if len(rows) != 8 or [x["instance"] for x in rows] != list(range(8)):
            raise ValueError("Missing or reordered task instances")
        if spec["visit_last"]:
            kinds = Counter(x["expected_revision"] for x in rows)
            if kinds != Counter(reconfirmed=4, reordered=4):
                raise ValueError("Revision strata changed")
        for x in rows:
            if (not low <= x["seed"] < high or x["task"] != spec["task"]
                    or x["task_id"] != spec["task_id"] or x["visit_last"] != spec["visit_last"]
                    or x["start_id"] != identifier(x["reset_xy"])):
                raise ValueError("Layout contract mismatch")
            start, goal = x["reset_xy"], x["goal_xyz"][:2]
            if (x["goal_xy"] is not None and x["goal_xy"] != goal) or x["goal_xyz"][2] <= 0:
                raise ValueError("Goal changed")
            if estimates(start, goal) != x["reset_estimates_m"] \
                    or global_order(start, goal) != x["reset_global_order"]:
                raise ValueError("Reset estimates changed")
            if spec["kind"] in ("adjacent", "long"):
                if x["goal_xy"] != endpoint(start, spec["order"], x["instance"]):
                    raise ValueError("Directed endpoint changed")
            elif dist(start, goal) < .10:
                raise ValueError("Natural task is below the travel envelope")
            if spec["visit_last"] and revision_kind(start, goal, spec["visit_last"]) != x["expected_revision"]:
                raise ValueError("Revision prediction changed")
    return layouts


def freeze(split, candidate, out):
    excluded = history(split)
    layouts = validate(split, sample(split, excluded), excluded)
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"candidate.json", read(candidate))
    design = out/"design.json"
    write_json(design, dict(created=datetime.now().astimezone().isoformat(),
                            contract=contract(split, candidate), excluded=sorted(excluded), layouts=layouts))
    write_json(out/"receipt.json", dict(design_sha256=digest(design), instances=80))
    print(split, "80 frozen paired instances", flush=True)


def frozen(folder, candidate):
    design_path = folder/"design.json"
    design = read(design_path)
    split = design["contract"]["split"]
    if (read(folder/"receipt.json")["design_sha256"] != digest(design_path)
            or design["contract"] != json.loads(json.dumps(contract(split, candidate)))):
        raise ValueError("Frozen split or candidate changed")
    return validate(split, design["layouts"], history(split))


def collect(protocol, candidate, out, train=False):
    layouts = frozen_train(protocol) if train else frozen(protocol, candidate)
    card = read(candidate)
    config = card["selected"]["config"]
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/"manifest.json"
    write_json(manifest, dict(created=datetime.now().astimezone().isoformat(),
                              split="train" if train else read(protocol/"design.json")["contract"]["split"],
                              design_sha256=digest(protocol/"design.json"), layouts=layouts,
                              candidate_sha256=digest(candidate), config=config,
                              collector_sha256=digest(HERE/"evolution_monitor.py")))
    raw = out/"raw.jsonl.gz"
    with gzip.open(raw, "xt", encoding="utf-8", compresslevel=3) as stream:
        for i, layout in enumerate(layouts, 1):
            runs = dict(current=execute_layout(layout), candidate=execute_layout(layout, config))
            stream.write(json.dumps(dict(layout=layout, runs=runs), allow_nan=False)+"\n")
            if i % 10 == 0:
                print(i, "paired layouts", flush=True)
    write_json(out/"receipt.json", dict(manifest_sha256=digest(manifest), raw_sha256=digest(raw),
                                       instances=len(layouts), runs=2*len(layouts)))
    print(out, len(layouts), "paired instances", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--collect", type=Path)
    parser.add_argument("--split", choices=tuple(RANGES), default="validation")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--train", action="store_true")
    args = parser.parse_args()
    if args.freeze:
        freeze(args.split, args.candidate, args.out)
    else:
        collect(args.collect, args.candidate, args.out, args.train)
