"""Freeze diagnostic proposals before running any verification branch."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym

import arm
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
import delay_sim
from delay_trial import visible, verify
from delay_grade import replay, physical
from delay_policy import solve
from harness.experience import identifier, fingerprint
from verify_agent import propose, question
from verify_plant import run, ARMS

BATCH=RESULTS/"phase3-6-2-check"
PRIOR=RESULTS/"phase3-6-2-check-run"
GRADES=RESULTS/"phase3-6-2-check-grade"


def sources():
    return {n:sha(HERE/n) for n in ("verify_plant.py","verify_trials.py","verify_agent.py",
                                     "command_guard.py","delay_grade.py","delay_trial.py","delay_policy.py")}


def old_design():
    d=verify(BATCH)
    require(d["runtime"]==fingerprint(), "old runtime changed")
    r=json.loads((PRIOR/"receipt.json").read_bytes())
    g=json.loads((GRADES/"verification.json").read_bytes())
    require(sha(PRIOR/"submissions.jsonl")==r["submissions"] and sha(BATCH/"receipt.json")==r["batch"]
            and sha(PRIOR/"receipt.json")==g["receipt"] and sha(GRADES/"cases.jsonl")==g["cases"]
            and not g["skipped"] and len(d["layouts"])==16,"unsealed inputs")
    return d


def fresh_layouts(exclude):
    used=set(exclude)
    layouts=[]
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(5100000,5150000):
            obs,_=env.reset(seed=seed)
            start,goal=obs["achieved_goal"],obs["desired_goal"]
            xy=start[:2].tolist()
            key=identifier(xy)
            if key in used or abs(goal[2]-start[2])>.001 or dist(xy,goal[:2])<.10:
                continue
            used.add(key)
            layouts.append(dict(seed=seed,reset_xy=xy,goal_xy=None,goal_xyz=goal.tolist(),
                                task="place",start_id=key,stratum="natural"))
            if len(layouts)==8:
                return layouts
    raise ValueError("no fresh layouts")


def contract(fresh):
    d=old_design()
    prior=set(d["excluded"]) | {l["start_id"] for l in d["layouts"]}
    require(len(prior)==676, "incomplete exclusion list")
    fixtures=d["fixtures"].copy()
    if fresh:
        fixtures.update(pulse61=dict(step=61,at=28),pulse62=dict(step=62,at=30),
                        pulse63=dict(step=63,at=32),slide=dict(step=66,friction=.01))
    return dict(fresh=fresh,inputs=sha(GRADES/"verification.json"),sources=sources(),
                runtime=fingerprint(),excluded=sorted(prior) if fresh else d["excluded"],
                fixtures=fixtures,arms=list(ARMS),phases=[0,38],diagnostic="audit",
                treatment="one chosen comparison per sealed diagnosis; one bank of matched arms per trajectory",
                arms_spec=dict(none="observe 0 and 38 ms",send="guard only vs none",
                    target="restore on reads at 0 and 38 ms vs none",dense="2 ms read only vs none",
                    fast="2 ms read and restore vs dense, separate timing control"),
                primary="new controlled placements among original stops; report task success separately",
                controlled="no touch before release, dual grip last 10 ms lower, <=25mm at 66, "
                           "all three release commands, no release target conflict, clear last 10 ms, "
                           "on table at 69, original task passed",
                other="quiet controls and wrong component, unexposed excluded; no second action after dense",
                layouts=fresh_layouts(prior) if fresh else d["layouts"])


def submit(t,f,phase,history=None):
    packet=visible(t,phase)
    if history is None:
        history=solve(packet,"audit")
    replay(packet,"audit",history,physical(t,f,phase))
    snapshot=question(history[-1]["answer"])
    return dict(history=history,input=json.loads(snapshot),proposal=propose(snapshot))


def fresh_one(job):
    layout,fixtures=job
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        runs={}
        for name,f in fixtures.items():
            # The isolated process uses the previous simulator with the new fixture parameters.
            delay_sim.FIXTURES["verify_case"]=f
            runs[name]=delay_sim.run(env,layout,"verify_case")
    return encode(dict(layout=layout,runs=runs))


def freeze(out,fresh):
    out.mkdir(parents=True,exist_ok=False)
    d=contract(fresh)
    write(out/"design.json",d)
    original=BATCH/"raw.jsonl.gz"
    histories={}
    if fresh:
        original=out/"original.jsonl.gz"
        with ProcessPoolExecutor(max_workers=4) as pool,gzip.open(original,"xt") as stream:
            for s in pool.map(fresh_one,[(l,d["fixtures"]) for l in d["layouts"]]):
                stream.write(s+"\n")
    else:
        for s,h in zip((GRADES/"cases.jsonl").read_bytes().splitlines(),
                       (PRIOR/"submissions.jsonl").read_bytes().splitlines(),strict=True):
            r=json.loads(s)
            histories[r["seed"],r["name"],r["phase"]]=json.loads(h)["audit"]
    entries=[]
    skipped=[]
    for l,raw in zip(d["layouts"],archive(original),strict=True):
        require(raw["layout"]==l and set(raw["runs"])==set(d["fixtures"]),"wrong batch")
        for name,f in d["fixtures"].items():
            t=raw["runs"][name]
            start=f.get("step",0)
            require(t["trace"][:start]==raw["runs"]["clean"]["trace"][:start],"prefix mismatch")
            if len(t["events"])<start:
                require(t==raw["runs"]["clean"],"unexpected unexposed trajectory")
                skipped.append([l["seed"],name])
                continue
            for phase in d["phases"]:
                key=(l["seed"],name,phase)
                old=None if fresh else histories.pop(key)
                entries.append(dict(seed=l["seed"],name=name,phase=phase,**submit(t,f,phase,old)))
    require(not histories,"missing diagnosis")
    path=out/"proposals.jsonl"
    with path.open("x") as stream:
        for r in entries:
            stream.write(encode(r)+"\n")
    write(out/"lock.json",dict(design=sha(out/"design.json"),proposals=sha(path),original=sha(original),
          submissions=len(entries),skipped=skipped))
    print("Frozen diagnoses",len(entries),"unexposed",skipped)


def locked(folder):
    d=json.loads((folder/"design.json").read_bytes())
    lock=json.loads((folder/"lock.json").read_bytes())
    original=folder/"original.jsonl.gz" if d["fresh"] else BATCH/"raw.jsonl.gz"
    require(sha(folder/"design.json")==lock["design"] and sha(folder/"proposals.jsonl")==lock["proposals"]
            and sha(original)==lock["original"] and sources()==d["sources"] and
            fingerprint()==d["runtime"],"modified evidence or code")
    return d,lock,original


def matched(job):
    layout,fixtures,names=job
    runs={}
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for name in names:
            runs[name]={m:run(env,layout,fixtures[name],m) for m in ARMS}
    return encode(dict(layout=layout,runs=runs))


def experiment(folder,out):
    d,lock,_=locked(folder)
    seal=sha(folder/"lock.json")
    jobs=[(l,d["fixtures"],[n for n in d["fixtures"] if [l["seed"],n] not in lock["skipped"]])
          for l in d["layouts"]]
    out.mkdir(parents=True,exist_ok=False)
    path=out/"raw.jsonl.gz"
    with ProcessPoolExecutor(max_workers=4) as pool,gzip.open(path,"xt",compresslevel=3) as stream:
        for i,line in enumerate(pool.map(matched,jobs),1):
            stream.write(line+"\n")
            print("Matched",i,"/",len(jobs),flush=True)
    require(sha(folder/"lock.json")==seal and sources()==d["sources"], "changed during run")
    write(out/"receipt.json",dict(lock=seal,raw=sha(path),branches=sum(len(j[2])*len(ARMS) for j in jobs)))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    opt=parser.add_mutually_exclusive_group(required=True)
    opt.add_argument("--freeze",choices=["archive","fresh"])
    opt.add_argument("--execute",type=Path)
    a=parser.parse_args()
    if a.freeze:
        freeze(a.out,a.freeze=="fresh")
    else:
        experiment(a.execute,a.out)
