"""3.5.1. Freeze unseen starts; compare dense replay to unchanged 40 ms commands."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import mujoco
import numpy as np

import arm
from audit_routes import digest
from cadence import INTERVALS, MODES, encode, observe, verify_baseline
from demo import HERE, write_json
from experience_data import A, B, online
from grade_holdout import public
from harness.experience import identifier
from harness.fetch import public_obs, reset_fetch
from holdout_routes import endpoint
from lower_trials import COUNTS, fixtures, frozen, history, rule, run_branch
from route_versions import seal, verified

OLD = HERE/"results/phase3-5-design"
FIRST, LIMIT = 1700000, 2200000


def design():
    earlier = rule()
    names = ("lower_trials.py", "grade_lower.py", "lower_shadow.py", "cadence.py",
             "cadence_trials.py", "grade_cadence.py", "route_versions.py")
    return dict(version="cadence-1", previous=digest(OLD/"protocol.json"),
                runtime=earlier["runtime"], sources={**earlier["sources"], **{
                    k:digest(HERE/k) for k in names}}, seeds=[FIRST,LIMIT], counts=COUNTS,
                strategy="first eligible reset by 3.5 geometry, exclude all prior starts",
                task="place", planner=earlier["planner"], max_steps=80, fixtures=fixtures(),
                tick_ms=2, control_ms=40, observation_ms=list(INTERVALS), modes=list(MODES),
                limits=earlier["limits"], labels=earlier["definition"]["loss"],
                secure=earlier["definition"]["secure"], ambiguous="other, report separately",
                timing=dict(clock="tick 0 is observation 60. All cadences phase aligned.",
                    prior="first alarm at or before start of disturbed command; never credited",
                    precursor="after disturbance begins but before first detached sample; separate",
                    timely="first alarm >= detach, strictly before dual recontact and table, by tick 120",
                    headroom="2*(min(first recontact,first touch,120)-alarm tick) ms, 0 at horizon",
                    useful="timely with positive headroom; separately report >=10, >=20, >=40 ms",
                    primary="all losses, including preblocked; paired gains and losses vs 40 per mode",
                    secondary="common losses with no preblock in any of the six comparisons",
                    safety="secure alarms by clean/lateral and per start; count ambiguous separately",
                    unit="paired observations, 18 branches per start, not independent trials"),
                checks="same 25D observations and goals at all 75 command ends; same contact ticks; same 40 ms alarms",
                decision="diagnostic only, never change or interrupt original commands")


def previous():
    seen = history()
    seen.update(x["start_id"] for x in frozen(OLD))
    if len(seen) != 396:
        raise ValueError("Incorrect prior split")
    return seen


def sample(seen):
    chosen, counts = [], Counter()
    seen = set(seen)
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(FIRST,LIMIT):
            obs, _ = env.reset(seed=seed)
            s, g = obs["achieved_goal"], obs["desired_goal"]
            start = s[:2].tolist()
            sid = identifier(start)
            if abs(s[2]-g[2]) > .001 or sid in seen:
                continue
            group, goal = "natural", None
            if counts[group] >= COUNTS[group] or dist(start,g[:2]) < .10:
                da, db = dist(start,A), dist(start,B)
                if max(da,db) < .27 or abs(da-db) < .04:
                    continue
                order = "AB" if da > db else "BA"
                group = order+("_long" if max(da,db) >= .30 else "_adjacent")
                if counts[group] >= COUNTS[group]:
                    continue
                goal = endpoint(start,order,counts[group])
                if goal is None:
                    continue
            chosen.append(dict(seed=seed, task="place", stratum=group, start_id=sid,
                reset_xy=start, goal_xy=goal, goal_xyz=[*(goal or g[:2].tolist()),float(g[2])]))
            counts[group] += 1
            seen.add(sid)
            if counts == COUNTS:
                return chosen
    raise ValueError("Incomplete geometry sample")


def freeze(out):
    old = previous()
    out.mkdir(parents=True, exist_ok=False)
    seal(out/"rules.json", dict(created=datetime.now().astimezone().isoformat(),
         design=design(), exclusions=identifier(sorted(old))))
    layouts = sample(old)
    seal(out/"protocol.json", dict(created=datetime.now().astimezone().isoformat(),
         rules_sha256=digest(out/"rules.json"),layouts=layouts))
    print("New starts", len(layouts), "through seed", layouts[-1]["seed"])


def inputs(folder):
    rules, batch = verified(folder/"rules.json"), verified(folder/"protocol.json")
    old = previous()
    layouts = batch["layouts"]
    ids = {x["start_id"] for x in layouts}
    if (rules["design"] != design() or rules["exclusions"] != identifier(sorted(old))
            or batch["rules_sha256"] != digest(folder/"rules.json") or ids & old
            or len(ids) != len(layouts) or len({x["seed"] for x in layouts}) != len(layouts)
            or Counter(x["stratum"] for x in layouts) != COUNTS
            or any(not FIRST <= x["seed"] < LIMIT or x["start_id"] != identifier(x["reset_xy"])
                   for x in layouts)):
        raise ValueError("Changed inputs or reused starts")
    return layouts


def dense_replay(env, layout, active, branch):
    """Hold each original control for 20 ticks. Extra sensor reads cannot advance time."""
    reset_fetch(env, layout["seed"], layout["goal_xy"])
    raw = env.unwrapped
    if raw.n_substeps != 20 or abs(raw.model.opt.timestep-.002) > 1e-12:
        raise ValueError("Changed physics clock")
    stream = []
    trace = active["trace"][:61]+branch["trace"]
    if len(trace) != 76:
        raise ValueError("Incomplete reference")
    for step, r in enumerate(trace[1:], 1):
        raw._set_action(np.asarray(r["action"], dtype=np.float32))
        if 61 <= step <= 66:
            for j in range(1,21):
                mujoco.mj_step(raw.model,raw.data)
                tick = (step-61)*20+j
                if j%5 == 0:
                    stream.append(encode(tick, public_obs(raw._get_obs(), step)))
                if arm.contacts(raw) != {k:branch["ticks"][k][tick-1] for k in ("fingers","table")}:
                    raise ValueError("Extra readings changed physical contacts")
        else:
            mujoco.mj_step(raw.model,raw.data,nstep=20)
        raw._step_callback()
        obs = raw._get_obs()
        if (r["step"] != step or not np.array_equal(obs["observation"],r["observation"])
                or not np.array_equal(obs["desired_goal"],r["goal"])):
            raise ValueError(f"40 ms observation changed at {step}")
    return stream


def measurement(env, layout, active, branch):
    stream = dense_replay(env, layout, active, branch)
    alarms = observe(public(active["trace"][21]),stream)
    verify_baseline(alarms,branch["shadow"])
    return dict(stream=stream, alarms=alarms)


def collect(protocol, out):
    layouts = inputs(protocol)
    out.mkdir(parents=True, exist_ok=False)
    seal(out/"manifest.json", dict(created=datetime.now().astimezone().isoformat(),
         protocol_sha256=digest(protocol/"protocol.json"),layouts=layouts,fixtures=fixtures()))
    archive = out/"raw.jsonl.gz"
    count = 0
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env, gzip.open(
            archive,"xt",encoding="utf8",compresslevel=1) as target:
        for i,x in enumerate(layouts,1):
            active = online(x)
            data = {}
            if len(active["trace"]) > 61 and active["trace"][61]["stage"] == "lower":
                for f in fixtures():
                    b = run_branch(x,active,f,env)
                    b["dense"] = measurement(env,x,active,b)
                    data[f["name"]] = b
            count += len(data)
            target.write(json.dumps(dict(layout=x,active=active,branches=data),allow_nan=False)+"\n")
            if i%8 == 0:
                print(i, "active", count, "verified dense branches", flush=True)
    write_json(out/"receipt.json",dict(active=len(layouts),branches=count,
               manifest_sha256=digest(out/"manifest.json"),raw_sha256=digest(archive)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze",action="store_true")
    mode.add_argument("--collect",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args = cli.parse_args()
    if args.freeze:
        freeze(args.out)
    else:
        collect(args.collect,args.out)
