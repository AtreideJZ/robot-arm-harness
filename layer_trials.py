"""3.6.8 frozen policy comparison with new command and actuator strengths."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import numpy as np
import arm
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
from harness.experience import fingerprint, identifier
from layer_review import MODES, PINS, PREV, route, summarize, verdict
from memory_trials import sources as base_sources
from release_trials import prepare, review, grade
from second_trials import baseline_rows, plan_actions, seal
from verify_grade import audit_arm
from verify_plant import run

DEV=RESULTS/"phase3-6-8-dev"
PIN="8406e533c69705ec498f0b9d17697d5f0f66cde26140a7a12971e7625c8303d5"


def sources():
    return {**base_sources(),**{k:sha(HERE/k) for k in
            ("layer_review.py","layer_trials.py","release_probe.py","release_trials.py")}}


def prior():
    require(all(sha(PREV/k)==h for k,h in PINS.items()) and sha(DEV/"verification.json")==PIN,"history changed")
    v=json.loads((DEV/"verification.json").read_bytes())
    require(v["decision"]["passed"] and v["cases"]==sha(DEV/"cases.jsonl")
            and v["design"]==sha(DEV/"design.json") and
            json.loads((DEV/"design.json").read_bytes())["code"]==sha(HERE/"layer_review.py"),"not frozen")
    return json.loads((PREV/"design.json").read_bytes())


def layouts(excluded):
    chosen,used=[],set(excluded)
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(7600000,7650000):
            obs,_=env.reset(seed=seed)
            start,goal=obs["achieved_goal"],obs["desired_goal"]
            xy=start[:2].tolist()
            key=identifier(xy)
            if key in used or abs(start[2]-goal[2])>.001 or dist(xy,goal[:2])<.10:
                continue
            used.add(key)
            chosen.append(dict(seed=seed,reset_xy=xy,start_id=key,goal_xy=None,goal_xyz=goal.tolist()))
            if len(chosen)==16:
                return chosen
    raise ValueError("insufficient layouts")


def design():
    old=prior()
    used=set(old["excluded"])|{l["start_id"] for l in old["layouts"]}
    require(len(used)==740 and old["runtime"]==fingerprint(),"history mismatch")
    fixtures={k:old["fixtures"][k] for k in
              ("clean","slide","buffer4","buffer6","s66t30","s66t32","s66t34","s61t36")}
    strata={k:"repeat" for k in fixtures}
    for value in (1,3,5,7,9,11,16,25):
        key=f"send{value}"
        fixtures[key]=dict(step=66,before=value/1000)
        strata[key]="send_new"
    for ms in (6,14,24,30,34):
        for value in (6,12,35,100):
            key=f"t{ms}v{value}"
            fixtures[key]=dict(step=66,at=ms,strength=value/1000)
            strata[key]="target_new"
    return dict(sources=sources(),runtime=fingerprint(),development=PIN,model=old["model"],
                excluded=sorted(used),layouts=layouts(used),fixtures=fixtures,strata=strata,
                phases=[0,38],modes=MODES,max_verifications=2,
                primary="On each phase, no paired loss vs inspect_all, selective or controlled originals, "
                        "strictly fewer trials and target reads vs inspect_all, all conditions exposed. "
                        "Keep legacy active. Report opened, all and each stratum separately.",
                rules="First choose process from public diagnosis. Layered sends to conflict for send, "
                      "selective otherwise. Visible_plus also reviews visible target conflicts. "
                      "Non-opened cases share legacy. Same 3.6.7 threshold and receipts; last trial only.")


class Pulse:
    """Per-environment adapter for the explicit all-zero mocap injection in verify_plant."""
    def __init__(self,utils,strength):
        require(type(strength) in (int,float) and 0<strength<=1,"invalid injection strength")
        self.utils=utils
        self.strength=strength
        self.calls=[]

    def __getattr__(self,key):
        return getattr(self.utils,key)

    def ctrl_set_action(self,m,d,action):
        if not np.array_equal(action,[0]*7+[1,1]):
            return self.utils.ctrl_set_action(m,d,action)
        require(not self.calls,"ambiguous pulse")
        # Normal Fetch commands have a nonzero rotation quaternion. Check the
        # effective actuator setpoints and the exact integration tick separately.
        base=[float(d.qpos[m.jnt_qposadr[j]]) for j in m.actuator_trnid[:,0]]
        altered=action.copy()
        altered[-2:]=self.strength
        self.utils.ctrl_set_action(m,d,altered)
        require(d.ctrl.tolist()==[v+self.strength for v in base],"incorrect setpoint")
        self.calls.append(dict(before=base,applied=d.ctrl.tolist()))


def simulate(env,layout,f,action):
    if "strength" not in f:
        return run(env,layout,f,action)
    raw=env.unwrapped
    patch=Pulse(raw._utils,f["strength"])
    raw._utils=patch
    try:
        t=run(env,layout,f,action)
    finally:
        raw._utils=patch.utils
    require(len(patch.calls)==1 and f["at"]>0 and
            t["events"][f["step"]-1]["applied"][f["at"]//2]==patch.calls[0]["applied"],
            "injection not integrated")
    t["pulse"]=patch.calls[0]
    return t


def worker(job):
    l,requests=job
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        runs={k:{a:simulate(env,l,f,a) for a in actions} for k,f,actions in requests}
    return encode(dict(seed=l["seed"],runs=runs))


def wave(out,d,n,requests,h):
    p=out/f"wave{n}"
    digest=seal(p.with_suffix(".json"),dict(previous=h,requests=requests))
    jobs=[(l,[(k,d["fixtures"][k],acts) for k,acts in requests[str(l["seed"])].items()]) for l in d["layouts"]]
    log=p.with_suffix(".jsonl.gz")
    with ProcessPoolExecutor(max_workers=4) as pool,gzip.open(log,"xt",compresslevel=3) as stream:
        for line in pool.map(worker,jobs):
            stream.write(line+"\n")
    require(sha(p.with_suffix(".json"))==digest and d["sources"]==sources(),"design drift")
    count=sum(len(acts) for req in requests.values() for acts in req.values())
    print("Wave",n,count,flush=True)
    return seal(out/f"wave{n}-receipt.json",dict(plan=digest,raw=sha(log),count=count))


def evaluate(rows,d,out,n):
    groups={l["seed"]:[] for l in d["layouts"]}
    for r in rows:
        groups[r["seed"]].append(r)
    logs=[archive(out/f"wave{i}.jsonl.gz") for i in range(n+1)]
    for seed,blocks in zip(groups,zip(*logs,strict=True),strict=True):
        require(all(b["seed"]==seed for b in blocks),"layout mismatch")
        checked=set()
        for r in groups[seed]:
            k=r["name"]
            base=blocks[0]["runs"][k]["none"]
            first=blocks[1]["runs"][k]
            second=blocks[2]["runs"].get(k,{}) if n==2 else {}
            if k not in checked:
                for a,t in (first if n==1 else second).items():
                    audit_arm(t,base,d["fixtures"][k],a)
                checked.add(k)
            paths=r["paths"]
            if n==1:
                # Old review functions see only the selected receipt for each arm.
                rec=review(r,first,d["model"]["threshold"])["records"]
                records={m:rec[v] for m,v in paths.items()}
                yield dict(r,records=records,second={m:v["action"] for m,v in records.items()})
            else:
                yield dict(grade(r,base,first,second),paths=paths,stratum=d["strata"][k])


def experiment(out):
    out.mkdir(parents=True,exist_ok=False)
    d=design()
    h=seal(out/"design.json",d)
    zero={str(l["seed"]):{k:["none"] for k in d["fixtures"]} for l in d["layouts"]}
    h=wave(out,d,0,zero,h)
    rows,skipped=baseline_rows(d,out)
    prepare(rows,d)
    for r in rows:
        q=encode(r["input"])
        r["paths"]={m:route(q,m) for m in MODES}
        # Retain only the inherited policies used in this comparison.
        r["first"]={m:r["first"][m] for m in sorted(set(r["paths"].values()))}
        r["requests"]={m:r["requests"][m] for m in r["first"]}
    h=seal(out/"first.json",dict(previous=h,rows=rows,skipped=skipped))
    h=wave(out,d,1,plan_actions(d,rows,"first"),h)
    rows=list(evaluate(rows,d,out,1))
    for r in rows:
        r["first"]={m:r["first"][v] for m,v in r["paths"].items()}
    h=seal(out/"second.json",dict(previous=h,rows=rows))
    h=wave(out,d,2,plan_actions(d,rows,"second"),h)
    rows=list(evaluate(rows,d,out,2))
    with (out/"cases.jsonl").open("x") as f:
        for r in rows:
            f.write(encode(r)+"\n")
    s=summarize(rows)
    decision=verdict(s,len(d["layouts"])*len(d["fixtures"]))
    write(out/"verification.json",dict(design=sha(out/"design.json"),previous=h,cases=sha(out/"cases.jsonl"),
                                      skipped=skipped,metrics=s,decision=decision))
    print(decision)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    experiment(p.parse_args().out)
