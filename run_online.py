"""3.2.2. Execute one proposed route per planner and reset. No reference runs here."""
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
from audit_routes import BUDGET, digest, protocol
from demo import write_json
from harness.dispatch import Planning
from harness.planner import GreedyPlanner, GlobalPlanner

PLANNERS = {"greedy": GreedyPlanner, "global": GlobalPlanner}
# Input coordinates only, sorted by Y within each start. No group or order column.
STARTS = {
    "place": {1257: (.696, .737), 1043: (.630, .696), 1356: (.751, .800), 1010: (.800, .890)},
    "hold": {1140: (.696, .737), 1002: (.630, .696), 1378: (.751, .800), 1347: (.800, .890)},
}
FIRST_SEED, PER_TASK = 2000, 16


def layouts():
    inputs = [dict(task=task, seed=seed, goal_xy=[1.38, y])
              for task, starts in STARTS.items() for seed, ys in starts.items() for y in ys]
    # Accept the first natural resets within the existing task envelope.
    counts = Counter()
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(FIRST_SEED, FIRST_SEED + 1000):
            obs, _ = env.reset(seed=seed)
            block, goal = obs["achieved_goal"], obs["desired_goal"]
            dz = goal[2] - block[2]
            task = "place" if abs(dz) <= .001 else "hold" if .10 <= dz <= .23 else None
            if task and counts[task] < PER_TASK and dist(block[:2], goal[:2]) >= .10:
                inputs.append(dict(task=task, seed=seed, goal_xy=None))
                counts[task] += 1
            if sum(counts.values()) == 2 * PER_TASK:
                return inputs
    raise ValueError("Not enough natural resets")


def config():
    spec = protocol()
    spec.pop("planner")
    spec["sha256"][Path(__file__).name] = digest(Path(__file__))
    spec.update(planners={k: cls.version for k, cls in PLANNERS.items()},
                estimates_order=["AB", "BA"], tie_order="AB", tie_tolerance_m=1e-9,
                estimates_m={"greedy": "first XY leg", "global": "sum of three XY legs"},
                select_at="confirmed_lift", first_natural_seed=FIRST_SEED, per_task=PER_TASK)
    return json.loads(json.dumps(spec))


def collect(out):
    inputs = layouts()
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/"manifest.json"
    write_json(manifest, dict(created=datetime.now().isoformat(), protocol=config(), inputs=inputs))
    archive = out/"raw.jsonl.gz"
    with gzip.open(archive, "xt", encoding="utf8") as file:
        for i, layout in enumerate(inputs, 1):
            pair = {"input": layout}
            for name, cls in PLANNERS.items():
                plan = Planning(cls())
                record = run(**layout, enforce=True, online=True, max_steps=BUDGET, planning=plan)
                pair[name] = dict(record, planning=plan.events)
            file.write(json.dumps(pair, allow_nan=False) + "\n")
            if i % 8 == 0:
                print(i, "pairs collected", flush=True)
    write_json(out/"receipt.json", dict(layouts=len(inputs), runs=len(inputs)*len(PLANNERS),
               raw_sha256=digest(archive), manifest_sha256=digest(manifest)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    collect(parser.parse_args().out)
