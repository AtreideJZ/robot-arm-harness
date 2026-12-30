"""3.6.4. Seal both rounds before opening their respective outcomes."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import arm
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
from harness.experience import fingerprint, identifier
from verify_agent import propose
from verify_plant import run, as_delay
from verify_trials import submit, locked
from verify_grade import score, audit_arm
from second_agent import MODES, first, feedback, choose, outcome

PHASES=(0,38)


def sources():
    return {name:sha(HERE/name) for name in (
        "second_trials.py","second_agent.py","verify_agent.py","verify_trials.py","verify_plant.py",
        "verify_grade.py","delay_trial.py","delay_policy.py","delay_grade.py","command_guard.py",
        "blind_data.py","blind_control.py","blind_session.py","blind_judge.py","query_agent.py","query_lab.py")}


def layouts(excluded):
    chosen=[]
    used=set(excluded)
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(5600000,5610000):
            obs,_=env.reset(seed=seed)
            start,goal=obs["achieved_goal"],obs["desired_goal"]
            xy=start[:2].tolist()
            key=identifier(xy)
            if key in used or abs(start[2]-goal[2])>.001 or dist(xy,goal[:2])<.1:
                continue
            used.add(key)
            chosen.append(dict(seed=seed,reset_xy=xy,start_id=key,goal_xy=None,goal_xyz=goal.tolist()))
            if len(chosen)==12:
                return chosen
    raise ValueError("missing layouts")


def design():
    previous,_,_=locked(RESULTS/"phase3-6-3-fresh-plan")
    excluded=set(previous["excluded"]) | {r["start_id"] for r in previous["layouts"]}
    require(len(excluded)==684,"wrong exclusions")
    fixtures=dict(previous["fixtures"],mid62=dict(step=62,at=20),late65=dict(step=65,at=32))
    return dict(sources=sources(),runtime=fingerprint(),excluded=sorted(excluded),
                fixtures=fixtures,layouts=layouts(excluded),phases=list(PHASES),modes=list(MODES),
                max_verifications=2,primary="last executed controlled placement, no best-of selection",
                costs="count each verification including unchanged repeat, and actual target reads; "
                      "exclude common diagnostic run. Identical physical runs shared within a wave only.",
                endpoints="gains and losses vs once; separate stops, silent quality gaps, unresolved; "
                          "do not pool phases or count fixtures as independent starts",
                rules="unchanged 3.6.3 first choice. Preplanned fast for target/dense. Retry fast for "
                      "any failure. Adaptive: check timing or new visible conflict or early touch. "
                      "Direct: replace target with fast at round one. No updates.")


def seal(path,value):
    write(path,value)
    return sha(path)


def worker(job):
    l,requests=job
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        results={name:{a:run(env,l,f,a) for a in acts} for name,f,acts in requests}
    return encode(dict(seed=l["seed"],runs=results))


def wave(folder,d,number,requests,previous):
    # One process per layout. No first-round alternatives from a future choice.
    p=folder/f"wave{number}"
    plan=p.with_suffix(".json")
    digest=seal(plan,dict(previous=previous,requests=requests))
    jobs=[]
    for l in d["layouts"]:
        req=[(name,d["fixtures"][name],actions) for name,actions in requests[str(l["seed"])].items()]
        jobs.append((l,req))
    log=p.with_suffix(".jsonl.gz")
    with ProcessPoolExecutor(max_workers=4) as pool,gzip.open(log,"xt",compresslevel=3) as stream:
        for line in pool.map(worker,jobs):
            stream.write(line+"\n")
    require(sha(plan)==digest and sources()==d["sources"],"changed during run")
    count=sum(len(acts) for req in requests.values() for acts in req.values())
    print("Wave",number,"physical runs",count,flush=True)
    return seal(folder/f"wave{number}-receipt.json",dict(plan=digest,raw=sha(log),count=count))


def plan_actions(d,rows,turn):
    requests={str(l["seed"]):{} for l in d["layouts"]}
    for r in rows:
        for a in r[turn].values():
            if a:
                requests[str(r["seed"])].setdefault(r["name"],set()).add(a)
    return {s:{k:sorted(v) for k,v in group.items()} for s,group in requests.items()}


def first_actions(action):
    return {m:first(m,action) for m in MODES}


def follow(r,scores):
    records={}
    for m,a in r["first"].items():
        s=feedback(r["input"],a,scores[a])
        records[m]=dict(feedback=json.loads(s),decision=choose(m,s))
    return dict(**r,records=records,second={m:x["decision"]["action"] for m,x in records.items()})


def finish(r,scores):
    metrics={}
    for mode,a in r["first"].items():
        b=r["second"][mode]
        selected=scores[b or a]
        metrics[mode]=dict(steps=[a]+([b] if b else []), controlled=selected["controlled"],
            success=selected["success"],touch=bool(selected["touch"]),stopped=selected["stopped"],
            reads=sum(scores[k]["reads"] for k in (a,b) if k),
            result=outcome(b,scores[a],selected))
    return dict(seed=r["seed"],name=r["name"],phase=r["phase"],original=scores["none"],
                input=r["input"],records=r["records"],metrics=metrics)


def summarize(rows):
    result={}
    for p in PHASES:
        group=[r for r in rows if r["phase"]==p]
        table={}
        for mode in MODES:
            s=[r["metrics"][mode] for r in group]
            refs=[r["metrics"]["once"] for r in group]
            table[mode]=dict(n=len(s),second=sum(len(x["steps"])-1 for x in s),
                cost=sum(len(x["steps"]) for x in s),reads=sum(x["reads"] for x in s),
                controlled=sum(x["controlled"] for x in s),success=sum(x["success"] for x in s),
                touch=sum(x["touch"] for x in s),
                stops=sum(r["original"]["stopped"] for r in group),
                stop_wins=sum(r["original"]["stopped"] and x["controlled"] for r,x in zip(group,s)),
                gain=sum(not y["controlled"] and x["controlled"] for x,y in zip(s,refs)),
                loss=sum(y["controlled"] and not x["controlled"] for x,y in zip(s,refs)),
                reasons=Counter(r["records"][mode]["decision"]["reason"] for r in group),
                results=Counter(x["result"] for x in s))
        result[str(p)]=table
    return result


def save(out,rows,previous):
    path=out/"cases.jsonl"
    with path.open("x") as stream:
        for r in rows:
            stream.write(encode(r)+"\n")
    result=summarize(rows)
    write(out/"verification.json",dict(previous=previous,cases=sha(path),metrics=result))
    for phase,table in result.items():
        print(phase,{m:(v["controlled"],v["gain"],v["loss"],v["cost"]) for m,v in table.items()})


def measure(t):
    return dict(**score(t),reads=sum(len(e["reads"]) for e in t["events"]))


def historical(part,out):
    # Development only. The old alternative outcomes are already known.
    plan=RESULTS/("phase3-6-3-"+part+"-plan")
    grade=RESULTS/("phase3-6-3-"+part+"-grade")
    locked(plan)
    report=json.loads((grade/"verification.json").read_bytes())
    path=grade/"cases.jsonl"
    require(sha(path)==report["cases"],"changed grades")
    old={(r["seed"],r["name"]):r for r in map(json.loads,path.read_bytes().splitlines())}
    rows=[]
    for q in map(json.loads,(plan/"proposals.jsonl").read_bytes().splitlines()):
        seed,name,phase=q["seed"],q["name"],q["phase"]
        scores=old[seed,name]["arms"]
        for a,v in scores.items():
            v["reads"]=(min(69,v["steps"])-60)*(20 if a in ("fast","dense") else 2)
        proposal=propose(encode(q["input"]))
        require(proposal==q["proposal"],"first decision drift")
        r=dict(seed=seed,name=name,phase=phase,input=q["input"],first=first_actions(proposal["action"]))
        rows.append(finish(follow(r,scores),scores))
    out.mkdir(parents=True,exist_ok=False)
    save(out,rows,seal(out/"design.json",dict(sources=sources(),old=sha(path),development=True)))


def baseline_rows(d,out):
    rows=[]
    skipped=[]
    for l,b in zip(d["layouts"],archive(out/"wave0.jsonl.gz"),strict=True):
        require(l["seed"]==b["seed"] and set(b["runs"])==set(d["fixtures"]),"wrong baseline")
        clean=b["runs"]["clean"]["none"]
        for name,f in d["fixtures"].items():
            t=b["runs"][name]["none"]
            step=f.get("step",0)
            require(t["trace"][:step]==clean["trace"][:step],"changed prefix")
            if len(t["events"])<step:
                require(t==clean,"unexpected unexposed change")
                skipped.append([l["seed"],name])
                continue
            audit_arm(t,t,f,"none")
            for phase in PHASES:
                q=submit(as_delay(t),f,phase)
                rows.append(dict(seed=l["seed"],name=name,phase=phase,**q,
                                 first=first_actions(q["proposal"]["action"])))
    return rows,skipped


def evaluate_wave(d,out,rows,number):
    grouped={l["seed"]:[] for l in d["layouts"]}
    for r in rows:
        grouped[r["seed"]].append(r)
    logs=[archive(out/f"wave{i}.jsonl.gz") for i in range(number+1)]
    for seed,blocks in zip(grouped,zip(*logs,strict=True),strict=True):
        require(all(b["seed"]==seed for b in blocks),"layout mismatch")
        cache={}
        for r in grouped[seed]:
            name=r["name"]
            base=blocks[0]["runs"][name]["none"]
            if name not in cache:
                scores={"none":measure(base)}
                for b in blocks[1:]:
                    for mode,t in b["runs"].get(name,{}).items():
                        audit_arm(t,base,d["fixtures"][name],mode)
                        value=measure(t)
                        require(mode not in scores or scores[mode]==value,"repeat drift")
                        scores[mode]=value
                cache[name]=scores
            scores=cache[name]
            if number==1:
                yield follow(r,scores)
            else:
                yield finish(r,scores)


def experiment(out):
    out.mkdir(parents=True,exist_ok=False)
    d=design()
    zero={str(l["seed"]):{name:["none"] for name in d["fixtures"]} for l in d["layouts"]}
    h=wave(out,d,0,zero,seal(out/"design.json",d))
    rows,skipped=baseline_rows(d,out)
    h=seal(out/"first.json",dict(previous=h,rows=rows,skipped=skipped))
    h=wave(out,d,1,plan_actions(d,rows,"first"),h)
    rows=list(evaluate_wave(d,out,rows,1))
    h=seal(out/"second.json",dict(previous=h,rows=rows))
    h=wave(out,d,2,plan_actions(d,rows,"second"),h)
    save(out,list(evaluate_wave(d,out,rows,2)),h)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("split",choices=("archive","fresh","check"))
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if a.split=="check":
        experiment(a.out)
    else:
        historical(a.split,a.out)
