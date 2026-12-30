"""Lock split and fixtures before sampling. Each worker resets Fetch for every branch."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
from math import dist
from pathlib import Path
import json

import gymnasium as gym
import arm
from blind_data import HERE, RESULTS, encode, require, sha, write
import command_sim
from delay_sim import FIXTURES, PHASES, run
from harness.experience import fingerprint, identifier
from readback_trials import old_starts, frozen, A, B, endpoint

SIZES = {"pilot":4, "check":8}


def sample(split, excluded):
    n = SIZES[split]
    counts = Counter()
    layouts = []
    taken = set(excluded)
    start = 4100000 if split=="pilot" else 4600000
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(start,start+50000):
            obs,_=env.reset(seed=seed)
            s,g=obs["achieved_goal"],obs["desired_goal"]
            xy=s[:2].tolist()
            sid=identifier(xy)
            if abs(g[2]-s[2])>.001 or sid in taken:
                continue
            group,goal="natural",None
            if counts[group]>=n or dist(xy,g[:2])<.10:
                da,db=dist(xy,A),dist(xy,B)
                if max(da,db)<.27 or abs(da-db)<.04:
                    continue
                order="AB" if da>db else "BA"
                group=order+("_long" if max(da,db)>=.30 else "_adjacent")
                if counts[group]>=n//4:
                    continue
                goal=endpoint(xy,order,counts[group])
                if goal is None:
                    continue
            layouts.append(dict(seed=seed,task="place",stratum=group,start_id=sid,reset_xy=xy,
                                goal_xy=goal,goal_xyz=[*(goal or g[:2].tolist()),float(g[2])]))
            taken.add(sid)
            counts[group]+=1
            if len(layouts)==2*n:
                return layouts
    raise ValueError("missing strata")


def sources(split):
    files=["delay_sim.py","delay_collect.py","command_sim.py","command_guard.py","readback_trials.py"]
    if split=="check":
        files+=["delay_policy.py","delay_trial.py","delay_grade.py","query_agent.py","query_lab.py",
                "blind_data.py","blind_judge.py","blind_control.py","blind_session.py"]
    return {name:sha(HERE/name) for name in files}


def plan(split,pilot):
    excluded = old_starts() | {r["start_id"] for r in frozen(RESULTS/"phase3-5-4-design")}
    require(len(excluded)==652, "old starts missing")
    parent=None
    if split=="check":
        prev=json.loads((pilot/"design.json").read_bytes())
        require(prev["split"]=="pilot" and len(prev["layouts"])==8, "pilot required")
        excluded.update(r["start_id"] for r in prev["layouts"])
        require(len(excluded)==660, "pilot overlap")
        parent=sha(pilot/"design.json")
    return dict(split=split, pilot=parent, excluded=sorted(excluded), runtime=fingerprint(),
                sources=sources(split), fixtures=FIXTURES, phases=list(PHASES),
                budget=2, views=["at_write","at_38ms"], windows=[1,3,"all"],
                unit="one separate diagnosis per observed phase, group by layout",
                cutoff="first original Gate refusal, else step 67",
                primary="exact observed layer AND step with witnesses on Gate stops, all reachable "
                        "branches retained; count silent conflicts separately; no unsupported claims",
                paired="report separately when clean passes that step; do not assume causality",
                costs="calls including gaps, rows returned; never pool phases as independent runs",
                layouts=sample(split,excluded))


def one(layout):
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        runs={name:run(env,layout,name) for name in FIXTURES}
        ref=command_sim.run(env,layout,"clean","shadow")
        require(all(runs["clean"][k]==ref[k] for k in ("trace","checks","decisions","success","end")),
                "clean drift")
        for name,f in FIXTURES.items():
            t=runs[name]
            step=f.get("step",0)
            if step:
                require(t["trace"][:step]==ref["trace"][:step], "unmatched prefix")
                if len(t["events"])<step:
                    require(t==runs["clean"], "changed before trigger")
        return encode(dict(layout=layout,runs=runs))


def collect(split,out,pilot=None,replay=None):
    out.mkdir(parents=True,exist_ok=False)
    design=plan(split,pilot)
    if replay:
        require(encode(json.loads((replay/"design.json").read_bytes()))==encode(design), "changed design")
    write(out/"design.json",design)
    path=out/"raw.jsonl.gz"
    with ProcessPoolExecutor(max_workers=4) as pool, gzip.open(path,"xt",encoding="utf8",compresslevel=4) as f:
        for line in pool.map(one,design["layouts"]):
            f.write(line+"\n")
    if replay:
        with gzip.open(replay/"raw.jsonl.gz") as a,gzip.open(path) as b:
            require(all(x==y for x,y in zip(a,b,strict=True)), "replay mismatch")
    receipt=dict(design=sha(out/"design.json"),raw=sha(path),matched_clean=len(design["layouts"]),
                 runs=len(design["layouts"])*len(FIXTURES),replayed=bool(replay))
    write(out/"receipt.json",receipt)
    print(receipt)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("split",choices=SIZES)
    for key in ("out","pilot","replay"):
        p.add_argument("--"+key,type=Path,required=key=="out")
    collect(**vars(p.parse_args()))
