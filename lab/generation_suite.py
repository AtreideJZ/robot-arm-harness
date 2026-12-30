"""3.9 freeze and collect targeted near-boundary task instances."""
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
from capability_baseline import A, B, endpoint, estimates, global_order
from demo import HERE, write_json
from evolution_monitor import execute_layout
from harness.experience import fingerprint, identifier
from task_generation import features, matches

RANGES = {"targeted": (9_300_000, 9_800_000), "final": (9_800_000, 10_300_000)}
GROUPS = (("AB", "long"), ("AB", "adjacent"), ("BA", "long"), ("BA", "adjacent"))
ARMS = ("risk", "contrast")
TARGETED = HERE/"results/phase3-9-targeted-design"


def contract(split, rule, candidate):
    return json.loads(json.dumps(dict(schema="fetch-targeted-task-split-v1", split=split,
        instances=80, groups=GROUPS, arms=ARMS, risk_per_group=10,
        contrast_total=40, contrast_per_group_max=20, max_per_group=30, seed_range=RANGES[split],
        risk_upper_margin_m2=.04, contrast_lower_margin_m2=.02, max_steps=80,
        rule_sha256=digest(rule), candidate_sha256=digest(candidate), runtime=fingerprint(),
        sampling="First eligible reset per group/arm; no outcomes, omissions or substitutions.",
        sources={name:digest(HERE/name) for name in
                 ("task_generation.py", "generation_suite.py", "generation_grade.py",
                  "evolution_monitor.py", "capability_baseline.py", "uv.lock")}), allow_nan=False))


def history(split):
    path = HERE/"results/phase3-8-test-design/design.json"
    design = read(path)
    ids = set(design["excluded"]) | {x["start_id"] for x in design["layouts"]}
    if len(ids) != 1016:
        raise ValueError("Missing prior starts")
    if split == "final":
        ids.update(x["start_id"] for x in frozen(TARGETED, TARGETED/"rule.json",
                                                TARGETED/"candidate.json"))
        if len(ids) != 1096:
            raise ValueError("Missing targeted starts")
    return ids


def sample(split, rule, excluded):
    selected = rule["selected"]
    if selected["direction"] != "at_least":
        raise ValueError("The frozen sampler expects the learned at_least rule")
    threshold = selected["threshold"]
    low, high = RANGES[split]
    counts = Counter()
    layouts, seen = [], set(excluded)
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(low, high):
            obs, _ = env.reset(seed=seed)
            start_xyz, goal_xyz = obs["achieved_goal"], obs["desired_goal"]
            if abs(goal_xyz[2]-start_xyz[2]) > .001:
                continue
            start = start_xyz[:2].tolist()
            key = identifier(start)
            if key in seen:
                continue
            da, db = dist(start, A), dist(start, B)
            far = max(da, db)
            if far < .27 or abs(da-db) < .04:
                continue
            order = "AB" if da > db else "BA"
            band = "long" if far >= .30 else "adjacent"
            for group_order, group_band in GROUPS:
                if order != group_order or band != group_band:
                    continue
                index = counts[group_order, group_band, "total"]
                if index >= 30:
                    continue
                goal = endpoint(start, order, index)
                if goal is None:
                    continue
                layout = dict(task_id=GROUPS.index((group_order, group_band))+1,
                              key=f"{group_order}_{group_band}", instance=index,
                              task="place", seed=seed, goal_xy=goal, visit_last=None,
                              expected_revision=None, reset_xy=start, start_id=key,
                              goal_xyz=[*goal, float(goal_xyz[2])],
                              reset_global_order=global_order(start, goal),
                              reset_estimates_m=estimates(start, goal),
                              first_legs_m=dict(A=da, B=db))
                if layout["reset_global_order"] != order:
                    raise AssertionError("Directed endpoint does not select the farther checkpoint")
                values = features(layout)
                risk = matches(selected, values)
                for branch in ARMS:
                    if branch == "contrast" and sum(counts[o,b,"contrast"] for o,b in GROUPS) >= 40:
                        continue
                    if counts[group_order, group_band, branch] >= (10 if branch == "risk" else 20):
                        continue
                    if branch == "risk":
                        accepted = risk and values[selected["feature"]] < threshold+.04
                    else:
                        accepted = not risk and values[selected["feature"]] >= threshold-.02
                    if not accepted:
                        continue
                    layout.update(arm=branch, arm_instance=counts[group_order, group_band, branch],
                                  rule_value=values[selected["feature"]])
                    layouts.append(layout)
                    seen.add(key)
                    counts[group_order, group_band, branch] += 1
                    counts[group_order, group_band, "total"] += 1
                    break
                break
            if all(counts[o,b,"risk"] == 10 for o,b in GROUPS) \
                    and sum(counts[o,b,"contrast"] for o,b in GROUPS) == 40:
                return layouts
    raise ValueError(f"Insufficient targeted resets: {counts}")


def validate(split, rule, layouts, excluded):
    selected = rule["selected"]
    threshold = selected["threshold"]
    low, high = RANGES[split]
    if len(layouts) != 80 or len({x["start_id"] for x in layouts}) != 80 \
            or len({x["seed"] for x in layouts}) != 80:
        raise ValueError("Wrong or repeated instances")
    if {x["start_id"] for x in layouts} & set(excluded):
        raise ValueError("Previously observed start")
    for order, band in GROUPS:
        for branch in ARMS:
            rows = [x for x in layouts if x["key"] == f"{order}_{band}" and x["arm"] == branch]
            if (branch == "risk" and len(rows) != 10) or (branch == "contrast" and len(rows) > 20) or [x["arm_instance"] for x in rows] != list(range(len(rows))):
                raise ValueError("Missing or reordered group/arm")
            for x in rows:
                if not low <= x["seed"] < high or x["start_id"] != identifier(x["reset_xy"]):
                    raise ValueError("Layout contract mismatch")
                if x["goal_xy"] != endpoint(x["reset_xy"], order, x["instance"]):
                    raise ValueError("Directed endpoint changed")
                if global_order(x["reset_xy"], x["goal_xy"]) != order \
                        or estimates(x["reset_xy"], x["goal_xy"]) != x["reset_estimates_m"]:
                    raise ValueError("Geometry changed")
                risk = matches(selected, features(x))
                valid = risk and x["rule_value"] < threshold+.04 if branch == "risk" \
                    else not risk and x["rule_value"] >= threshold-.02
                if not valid:
                    raise ValueError("Rule band changed")
    if sum(x["arm"] == "contrast" for x in layouts) != 40:
        raise ValueError("Contrast quota changed")
    return layouts


def freeze(split, rule, candidate, out):
    excluded = history(split)
    layouts = validate(split, read(rule), sample(split, read(rule), excluded), excluded)
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"rule.json", read(rule))
    write_json(out/"candidate.json", read(candidate))
    design = out/"design.json"
    write_json(design, dict(created=datetime.now().astimezone().isoformat(),
                            contract=contract(split, rule, candidate), excluded=sorted(excluded),
                            layouts=layouts))
    write_json(out/"receipt.json", dict(design_sha256=digest(design), instances=80))
    print(split, "80 targeted instances frozen", flush=True)


def frozen(folder, rule, candidate):
    path = folder/"design.json"
    design = read(path)
    split = design["contract"]["split"]
    if (read(folder/"receipt.json")["design_sha256"] != digest(path)
            or design["contract"] != contract(split, rule, candidate)):
        raise ValueError("Frozen split, rule or candidate changed")
    return validate(split, read(rule), design["layouts"], history(split))


def collect(protocol, candidate, out):
    rule, card = protocol/"rule.json", protocol/"candidate.json"
    layouts = frozen(protocol, rule, candidate)
    config = read(candidate)["selected"]["config"]
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/"manifest.json"
    write_json(manifest, dict(created=datetime.now().astimezone().isoformat(),
                              split=read(protocol/"design.json")["contract"]["split"],
                              design_sha256=digest(protocol/"design.json"),
                              rule_sha256=digest(rule), candidate_sha256=digest(candidate),
                              layouts=layouts, config=config,
                              collector_sha256=digest(HERE/"evolution_monitor.py")))
    raw = out/"raw.jsonl.gz"
    with gzip.open(raw, "xt", encoding="utf-8", compresslevel=3) as stream:
        for i, layout in enumerate(layouts, 1):
            runs = dict(current=execute_layout(layout), candidate=execute_layout(layout, config))
            stream.write(json.dumps(dict(layout=layout, runs=runs), allow_nan=False)+"\n")
            if i % 10 == 0:
                print(i, "targeted pairs", flush=True)
    write_json(out/"receipt.json", dict(manifest_sha256=digest(manifest), raw_sha256=digest(raw),
                                       instances=80, runs=160))
    print(out, "80 targeted pairs", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--collect", type=Path)
    parser.add_argument("--split", choices=tuple(RANGES), default="targeted")
    parser.add_argument("--rule", type=Path)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.freeze:
        if not args.rule:
            parser.error("--rule is required with --freeze")
        freeze(args.split, args.rule, args.candidate, args.out)
    else:
        collect(args.collect, args.candidate, args.out)
