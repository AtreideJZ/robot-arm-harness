"""Freeze 3.5 reset-only geometry. Run the active original, then isolated Place branches."""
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
from audit_online import read
from audit_routes import digest
from demo import HERE,write_json
from experience_data import A,B,online
from grade_holdout import public
from harness.checkpoints import OnlineCheckpointTask
from harness.experience import fingerprint,identifier
from harness.fetch import open_fetch,reset_fetch
from harness.route_score import score_route
from harness.skills import Cursor
from holdout_routes import PRIOR,endpoint,previous
from lower_shadow import LIMITS,MODES,observe
from route_versions import seal,verified

FIRST,LIMIT = 1100000,1600000
COUNTS = dict(natural=16,AB_long=16,BA_long=16,AB_adjacent=8,BA_adjacent=8)
HISTORY = PRIOR/"phase3-4-design/protocol.json"


def fixtures():
    items = [dict(name="clean",kind="clean",start=None,end=None,value=None)]
    for name,value in (("x_minus",-.75),("x_plus",.75)):
        items.append(dict(name=name,kind="lateral",start=62,end=62,value=value))
    for k,v,steps in (("open",1.,range(61,67)),("pulse",.018,range(61,67)),("weak",.006,(62,64,66))):
        for s in steps:
            items.append(dict(name=f"{k}_{s}",kind=k,start=s,end=66 if k=="open" else s,value=v))
    return items


def rule():
    return dict(version="lower-shadow-v1",runtime=fingerprint(),seeds=[FIRST,LIMIT],counts=COUNTS,
                sample="first eligible reset per stratum using 3.4 endpoint geometry; no outcome filtering",
                task="place",planner="global-xy-v1/empty",max_steps=80,fixtures=fixtures(),
                observers=list(MODES),limits=LIMITS,control_steps=[61,66],tick_ms=2,steps_per_action=20,
                definition=dict(secure="all 120 physics ticks with both fingers, no table and final success",
                                loss="at least 5 consecutive ticks without either finger before table and release",
                                ambiguous="all other traces, reported separately",
                                prior="first denial strictly before the fixture; no detection credit",
                                timely="first alert at/after injection through decision 66, strictly before table",
                                missed="no denial by 66, or denial at/after table; prior excluded",
                                lead="only actual pre-release table events; separate timing for late alarms",
                                independent_unit="one reset; branches from one reset are paired, not independent",
                                decision="diagnostic only; no change to active policy"),
                prior_protocol=digest(HISTORY),sources={k:digest(HERE/k) for k in (
                  "lower_trials.py","lower_shadow.py","grade_lower.py","holdout_routes.py",
                  "grade_holdout.py","experience_data.py","audit_intervention.py","audit_planner.py")})


def history():
    older = previous()
    if digest(HISTORY)!=read(PRIOR/"phase3-4-release/assessment.json")["evidence"]["protocol"]:
        raise ValueError("Unrecognized prior split")
    older.update(x["start_id"] for x in verified(HISTORY)["layouts"])
    if len(older)!=332:
        raise ValueError("Missing prior starts")
    return older


def sample(excluded):
    seen,counts,layouts = set(excluded),Counter(),[]
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(FIRST,LIMIT):
            obs,_=env.reset(seed=seed)
            s,g=obs["achieved_goal"],obs["desired_goal"]
            if abs(g[2]-s[2])>.001:
                continue
            start=s[:2].tolist()
            group,goal="natural",None
            if counts[group]>=COUNTS[group] or dist(start,g[:2])<.10:
                da,db=dist(start,A),dist(start,B)
                long=max(da,db)
                if long<.27 or abs(da-db)<.04:
                    continue
                order="AB" if da>db else "BA"
                group=order+("_long" if long>=.30 else "_adjacent")
                if counts[group]>=COUNTS[group]:
                    continue
                goal=endpoint(start,order,counts[group])
                if goal is None:
                    continue
            sid=identifier(start)
            if sid in seen:
                continue
            seen.add(sid)
            counts[group]+=1
            layouts.append(dict(seed=seed,task="place",stratum=group,start_id=sid,reset_xy=start,
                                goal_xy=goal,goal_xyz=[*(goal or g[:2].tolist()),float(g[2])]))
            if counts==COUNTS:
                return layouts
    raise ValueError(f"Unfilled strata: {counts}")


def freeze(out):
    old=history()
    out.mkdir(parents=True,exist_ok=False)
    seal(out/"rules.json",dict(created=datetime.now().astimezone().isoformat(),rule=rule(),
                               previous=identifier(sorted(old))))
    layouts=sample(old)
    seal(out/"protocol.json",dict(created=datetime.now().astimezone().isoformat(),
         rules_sha256=digest(out/"rules.json"),layouts=layouts))
    print("Frozen",len(layouts),"starts, last seed",layouts[-1]["seed"],flush=True)


def frozen(folder):
    rules,protocol=verified(folder/"rules.json"),verified(folder/"protocol.json")
    layouts=protocol["layouts"]
    ids={x["start_id"] for x in layouts}
    old=history()
    if (rules["rule"]!=rule() or protocol["rules_sha256"]!=digest(folder/"rules.json")
            or identifier(sorted(old))!=rules["previous"] or ids&old or len(ids)!=len(layouts)
            or len({x["seed"] for x in layouts})!=len(layouts)
            or any(x["start_id"]!=identifier(x["reset_xy"]) or not FIRST<=x["seed"]<LIMIT for x in layouts)
            or Counter(x["stratum"] for x in layouts)!=COUNTS):
        raise ValueError("Changed inputs, implementation or previously seen reset")
    return layouts


def intervention(action,fixture,step):
    out=action.copy()
    if fixture["start"] is not None and fixture["start"]<=step<=fixture["end"]:
        out[0 if fixture["kind"]=="lateral" else 3]=fixture["value"]
    return out


def contacts_at_ticks(env,layout,trace):
    """Independent MuJoCo replay. The 2 ms samples are never passed to either observer."""
    reset_fetch(env,layout["seed"],layout["goal_xy"])
    raw=env.unwrapped
    if raw.n_substeps!=20 or abs(raw.model.opt.timestep-.002)>1e-12:
        raise ValueError("Changed simulation clock")
    fingers,table=[],[]
    for row in trace[1:67]:
        raw._set_action(np.asarray(row["action"],dtype=np.float32))
        if row["step"]<=60:
            mujoco.mj_step(raw.model,raw.data,nstep=20)
        else:
            for _ in range(20):
                mujoco.mj_step(raw.model,raw.data)
                pair=arm.contacts(raw)
                fingers.append(pair["fingers"])
                table.append(pair["table"])
        raw._step_callback()
        if row["step"]>=60:
            current=raw._get_obs()
            if (not np.allclose(current["observation"],row["observation"],atol=1e-8,rtol=0)
                    or not np.array_equal(current["desired_goal"],row["goal"])
                    or arm.contacts(raw)!={k:row[k] for k in ("fingers","table")}):
                raise ValueError("Fine replay diverged")
    return dict(fingers=fingers,table=table)


def run_branch(layout,active,fixture,replay):
    """Reproduce the signed prefix. Only this diagnostic simulator runs past a denial."""
    actions,commands=[],[]
    with open_fetch("place",layout["seed"],goal_xy=layout["goal_xy"],max_steps=80,events=actions) as sim:
        spec=OnlineCheckpointTask.from_task(sim.spec)
        for r in active["trace"][1:61]:
            sim.step(r["stage"],r["action"],target_id=r.get("target_id"))
        cursor=Cursor.start("Place",spec,sim.observation)
        while cursor:
            requested=cursor.propose(sim.observation)
            commands.append(requested.tolist())
            applied=intervention(requested,fixture,sim.observation.step+1)
            nxt=sim.step(cursor.move.stage,applied)
            cursor=cursor.advance(nxt.obs)
    base,trace=sim.result("plan_complete")
    if (trace[:61]!=active["trace"][:61] or actions[:60]!=active["actions"][:60] or len(trace)!=76):
        raise ValueError("Different approach to Place")
    if fixture["kind"]=="clean" and (trace[:len(active["trace"])]!=active["trace"]
                                       or actions[:len(active["actions"])]!=active["actions"]):
        raise ValueError("Control prefix did not reproduce")
    # This pass ends at the first release decision. No final score, perturbation, raw
    # finger contact, or next observation is part of the public input.
    shadow=observe(((r["stage"],public(r)) for r in trace[:67]),spec)
    ticks=contacts_at_ticks(replay,layout,trace)
    result=score_route(spec,active["result"]["route"]["order"],trace,base)
    return dict(trace=trace[61:],commands=commands,actions=actions[60:],ticks=ticks,
                shadow=shadow,result=result)


def collect(protocol,out):
    layouts=frozen(protocol)
    out.mkdir(parents=True,exist_ok=False)
    seal(out/"manifest.json",dict(created=datetime.now().astimezone().isoformat(),
         protocol_sha256=digest(protocol/"protocol.json"),layouts=layouts,fixtures=fixtures()))
    raw=out/"raw.jsonl.gz"
    total=0
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as replay, gzip.open(
            raw,"xt",encoding="utf8",compresslevel=1) as f:
        for i,x in enumerate(layouts,1):
            active=online(x)
            branches={}
            if len(active["trace"])>61 and active["trace"][61]["stage"]=="lower":
                for fixture in fixtures():
                    branches[fixture["name"]]=run_branch(x,active,fixture,replay)
            total+=len(branches)
            f.write(json.dumps(dict(layout=x,active=active,branches=branches),allow_nan=False)+"\n")
            if i%8==0:
                print(i,"active",total,"diagnostic",flush=True)
    write_json(out/"receipt.json",dict(active=len(layouts),branches=total,
               manifest_sha256=digest(out/"manifest.json"),raw_sha256=digest(raw)))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze",action="store_true")
    mode.add_argument("--collect",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    a=cli.parse_args()
    if a.freeze:
        freeze(a.out)
    else:
        collect(a.collect,a.out)
