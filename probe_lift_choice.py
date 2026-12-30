"""Diagnostic only. Can natural pick motion change the route relative to using reset XY?"""
import argparse
from collections import Counter
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym

import arm
from audit_intervention import run
from audit_planner import verify_dispatch
from audit_routes import BUDGET, digest
from demo import write_json
from harness.checkpoints import POINTS
from harness.dispatch import Planning
from run_online import PLANNERS, config

FIRST, COUNT, GAP_M = 3000, 8, .001


def margin(name, xy, goal):
    """Positive values favour B first. A-B distance cancels for complete routes."""
    (_, a), (_, b) = POINTS
    value = dist(xy, a) - dist(xy, b)
    return value if name == "greedy" else value + (dist(b, goal) - dist(a, goal))


def select():
    counts, inputs = Counter(), []
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(FIRST, FIRST + 50000):
            obs, _ = env.reset(seed=seed)
            block, goal = obs["achieved_goal"], obs["desired_goal"]
            dz = goal[2] - block[2]
            task = "place" if abs(dz) <= .001 else "hold" if .10 <= dz <= .23 else None
            if not task or dist(block[:2], goal[:2]) < .10:
                continue
            for name in PLANNERS:
                gap = margin(name, block[:2], goal[:2])
                if counts[name] < COUNT and abs(gap) <= GAP_M:
                    inputs.append(dict(task=task, seed=seed, near_tie=name, reset_gap_m=gap))
                    counts[name] += 1
                    break
            if min(counts[name] for name in PLANNERS) == COUNT:
                return inputs
    raise ValueError("Insufficient near ties")


def probe(out):
    inputs = select()
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"manifest.json", dict(protocol=config(), first_seed=FIRST, per_strategy=COUNT,
               reset_gap_limit_m=GAP_M, inputs=inputs, script_sha256=digest(Path(__file__))))
    archive = out/"raw.jsonl.gz"
    cases = []
    with gzip.open(archive, "xt", encoding="utf8") as file:
        for layout in inputs:
            pair, case = {"input": layout}, layout.copy()
            for name, cls in PLANNERS.items():
                plan = Planning(cls())
                run_log = run(layout["task"], layout["seed"], enforce=True, planning=plan,
                              online=True, max_steps=BUDGET)
                verify_dispatch(run_log, plan.events)
                pair[name] = dict(run_log, planning=plan.events)
                trace = run_log["trace"]
                goal = trace[0]["goal"][:2]
                xy = [trace[i]["block"][:2] for i in (0, 21)]
                gaps = [margin(name, p, goal) for p in xy]
                reset, lifted = ["BA" if x > 1e-9 else "AB" for x in gaps]
                choice = plan.events[1]["proposal"]
                ab, ba = choice["estimates_m"]
                if (abs(ab - ba - gaps[1]) > 1e-12 or choice["based_on_step"] != 21
                        or choice["target"] != lifted[0] or plan.events[1]["first_executed_step"] != 22
                        or run_log["actions"][21]["target_id"] != lifted[0]
                        or run_log["result"]["route"]["order"] != lifted):
                    raise AssertionError("Dispatch did not follow the lift observation")
                case[name] = dict(reset_xy_m=xy[0], lift_xy_m=xy[1], goal_xy_m=goal,
                                  reset_gap_m=gaps[0], lift_gap_m=gaps[1], from_reset=reset,
                                  from_lift=lifted, changed=reset != lifted,
                                  action_22=run_log["actions"][21], success=run_log["result"]["success"])
            if pair["global"]["trace"][:22] != pair["greedy"]["trace"][:22]:
                raise AssertionError("Different lift observations")
            cases.append(case)
            file.write(json.dumps(pair, allow_nan=False) + "\n")
    summary = {name: dict(selected_near_ties=sum(c["near_tie"] == name for c in cases),
                         changed_in_own_band=sum(c[name]["changed"] for c in cases if c["near_tie"] == name),
                         changed_seeds=[c["seed"] for c in cases if c[name]["changed"]],
                         successes=sum(c[name]["success"] for c in cases)) for name in PLANNERS}
    write_json(out/"verification.json", dict(summary=summary, cases=cases, raw_sha256=digest(archive)))
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    probe(parser.parse_args().out)
