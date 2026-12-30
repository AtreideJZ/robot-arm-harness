"""3.6.5. Frozen memory versus controls. Time physical trials outside deterministic logs."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from math import dist
from pathlib import Path
from time import perf_counter_ns

import gymnasium as gym
import arm
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
from harness.experience import fingerprint, identifier
from verify_grade import audit_arm
from verify_plant import run
from second_agent import feedback
from second_trials import baseline_rows, finish, measure, plan_actions, seal, sources as previous_sources
from diagnosis_memory import MODES, freeze, initial, load, next_trial, opening, train

PRIOR = RESULTS/"phase3-6-4-check/design.json"
EXTRA = dict(start62=(62,0), near61=(61,32), early63=(63,4), middle64=(64,26),
             later65=(65,34), middle66=(66,12))


def sources():
    return {**previous_sources(), **{k:sha(HERE/k) for k in
            ("memory_trials.py","diagnosis_memory.py","delay_sim.py","interrupt.py")}}


def layouts(excluded):
    used, chosen = set(excluded), []
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(6100000,6150000):
            obs,_ = env.reset(seed=seed)
            start,goal = obs["achieved_goal"],obs["desired_goal"]
            xy = start[:2].tolist()
            key = identifier(xy)
            if key in used or abs(start[2]-goal[2])>.001 or dist(xy,goal[:2])<.10:
                continue
            used.add(key)
            chosen.append(dict(seed=seed, reset_xy=xy, start_id=key, goal_xy=None, goal_xyz=goal.tolist()))
            if len(chosen)==16:
                return chosen
    raise ValueError("incomplete batch")


def design(pin):
    require(sha(PRIOR)=="e8f98be216cd0c615d3eddae0d24568c1ace52d51b78e0d82e0ebbf1a558aefc", "prior changed")
    prev = json.loads(PRIOR.read_bytes())
    excluded = set(prev["excluded"]) | {x["start_id"] for x in prev["layouts"]}
    require(len(excluded)==696 and fingerprint()==prev["runtime"], "history mismatch")
    fixtures = dict(prev["fixtures"], **{k:dict(step=s,at=t) for k,(s,t) in EXTRA.items()})
    require(len(set(map(encode,fixtures.values())))==23, "overlapping perturbations")
    return dict(sources=sources(), runtime=fingerprint(), memory=pin, prior=sha(PRIOR),
                excluded=sorted(excluded), layouts=layouts(excluded), fixtures=fixtures,
                novel=list(EXTRA), phases=[0,38], modes=list(MODES), max_verifications=2,
                primary="38 ms; 0 ms separate robustness view. Last executed controlled placement.",
                costs="Include each trial and target read except common baseline. Shared within wave. "
                      "Sum perf_counter_ns around run per policy. Timing descriptive only.",
                controls="Empty: no fast rules. Adaptive: 3.6.4. Direct quality: fast instead of target "
                         "without dense retry. Direct adaptive: fast plus feedback. Same quality check.",
                release="Keep adaptive unless first choices change at 38 ms, no paired losses vs any "
                        "control at either phase, and versus each adaptive and direct policy at 38 ms "
                        "either more controlled, or no more reads and trials and strictly fewer of one. "
                        "Incomplete or unexposed conditions bar promotion. Experiment version only.")


def worker(job):
    l, requests = job
    runs, timers = {}, {}
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for name,f,actions in requests:
            runs[name], timers[name] = {}, {}
            for a in actions:
                start = perf_counter_ns()
                t = run(env,l,f,a)
                timers[name][a] = perf_counter_ns()-start
                runs[name][a] = t
    return encode(dict(seed=l["seed"],runs=runs)), timers


def wave(folder,d,n,requests,previous):
    p = folder/f"wave{n}"
    plan = p.with_suffix(".json")
    digest = seal(plan,dict(previous=previous,requests=requests))
    jobs = [(l, [(k,d["fixtures"][k],v) for k,v in requests[str(l["seed"])].items()])
            for l in d["layouts"]]
    log = p.with_suffix(".jsonl.gz")
    times = {}
    with ProcessPoolExecutor(max_workers=4) as pool, gzip.open(log,"xt",compresslevel=3) as stream:
        for (layout,_),(line,timer) in zip(jobs,pool.map(worker,jobs),strict=True):
            times[str(layout["seed"])] = timer
            stream.write(line+"\n")
    require(sha(plan)==digest and sources()==d["sources"],"changed during run")
    count = sum(len(acts) for req in requests.values() for acts in req.values())
    print("Wave",n,"physical runs",count,flush=True)
    write(folder/f"time{n}.json",times)
    return seal(folder/f"wave{n}-receipt.json",dict(plan=digest,raw=sha(log),count=count))


def policy(model):
    # No provenance, layout identities or fixture labels are passed to the chooser.
    return dict(interval=model["interval"],retry=model["retry"])


def first_round(rows,model):
    for r in rows:
        q = encode(r["input"])
        r["first"] = {m:initial(m,q,policy(model) if m=="learned" else None) for m in MODES}
        r["delta"] = opening(r["input"]) if r["proposal"]["action"]=="target" else None


def second_round(r,scores,model):
    records = {}
    for m,a in r["first"].items():
        s = feedback(r["input"],a,scores[a])
        records[m] = dict(feedback=json.loads(s),
                          decision=next_trial(m,s,policy(model) if m=="learned" else None))
    return dict(**r,records=records,second={m:v["decision"]["action"] for m,v in records.items()})


def evaluate(d,out,rows,n,model):
    groups = {l["seed"]:[] for l in d["layouts"]}
    for r in rows:
        groups[r["seed"]].append(r)
    logs = [archive(out/f"wave{i}.jsonl.gz") for i in range(n+1)]
    for seed,blocks in zip(groups,zip(*logs,strict=True),strict=True):
        require(all(b["seed"]==seed for b in blocks),"wrong layout")
        cache = {}
        for r in groups[seed]:
            k = r["name"]
            if k not in cache:
                base = blocks[0]["runs"][k]["none"]
                scores = {"none":measure(base)}
                for b in blocks[1:]:
                    for a,t in b["runs"].get(k,{}).items():
                        audit_arm(t,base,d["fixtures"][k],a)
                        v = measure(t)
                        require(a not in scores or scores[a]==v,"repeat drift")
                        scores[a] = v
                cache[k] = scores
            scores = cache[k]
            if n==1:
                yield second_round(r,scores,model)
            else:
                yield dict(**finish(r,scores),delta=r["delta"],novel=k in d["novel"])


def summarize(rows,times):
    result = {}
    for scope in ("all","known","novel"):
        result[scope] = {}
        for p in (0,38):
            table = {m:Counter() for m in MODES}
            for r in rows:
                if r["phase"]!=p or scope!="all" and r["novel"]!=(scope=="novel"):
                    continue
                x = r["metrics"]["learned"]
                for m,v in r["metrics"].items():
                    steps = v["steps"]
                    elapsed = sum(times[i][str(r["seed"])][r["name"]][a] for i,a in enumerate(steps))
                    table[m].update(dict(n=1, controlled=int(v["controlled"]), trials=len(steps),
                        reads=v["reads"], ns=elapsed, success=int(v["success"]), touch=int(v["touch"]),
                        original=int(r["original"]["controlled"]), stopped=int(r["original"]["stopped"]),
                        stop_wins=int(r["original"]["stopped"] and v["controlled"]),
                        regression=int(r["original"]["controlled"] and not v["controlled"]),
                        changed=int(x["steps"][0]!=steps[0]), gain=int(x["controlled"] and not v["controlled"]),
                        loss=int(v["controlled"] and not x["controlled"])))
            result[scope][str(p)] = table
    return result


def release(table,expected):
    reasons = []
    main = table["38"]
    x = main["learned"]
    if not main["adaptive"]["changed"]:
        reasons.append("no_first_choice_change")
    for p,group in table.items():
        if group["learned"]["n"]!=expected or group["learned"]["regression"]:
            reasons.append("coverage_or_regression_"+p)
        for m,v in group.items():
            if v["loss"]:
                reasons.append("lost_vs_"+m+"_"+p)
    for m in ("adaptive","direct_quality","direct_adaptive"):
        y = main[m]
        if x["controlled"]<=y["controlled"] and not (
                x["reads"]<=y["reads"] and x["trials"]<=y["trials"] and
                (x["reads"]<y["reads"] or x["trials"]<y["trials"])):
            reasons.append("no_dominance_vs_"+m)
    return dict(active="adaptive" if reasons else "learned",fallback="adaptive",reasons=reasons)


def resolve(folder,rollback=False):
    d = json.loads((folder/"design.json").read_bytes())
    report = json.loads((folder/"verification.json").read_bytes())
    require(d["sources"]==sources() and d["runtime"]==fingerprint() and
            report["design"]==sha(folder/"design.json") and report["cases"]==sha(folder/"cases.jsonl"),
            "release mismatch")
    times = [json.loads((folder/f"time{i}.json").read_bytes()) for i in (1,2)]
    rows = list(map(json.loads,(folder/"cases.jsonl").read_bytes().splitlines()))
    metrics = summarize(rows,times)
    verdict = release(metrics["all"],len(d["layouts"])*len(d["fixtures"]))
    require(metrics==report["metrics"] and verdict==report["release"],"invalid release")
    if rollback or verdict["active"]=="adaptive":
        return "adaptive", None
    return "learned", policy(load(folder/"memory",d["memory"]))


def experiment(out):
    out.mkdir(parents=True,exist_ok=False)
    folder = out/"memory"
    freeze(folder)
    pin = sha(folder/"manifest.json")
    model = load(folder,pin)
    d = design(pin)
    zero = {str(l["seed"]):{k:["none"] for k in d["fixtures"]} for l in d["layouts"]}
    h = wave(out,d,0,zero,seal(out/"design.json",d))
    rows,skipped = baseline_rows(d,out)
    first_round(rows,model)
    h = seal(out/"first.json",dict(previous=h,rows=rows,skipped=skipped))
    h = wave(out,d,1,plan_actions(d,rows,"first"),h)
    rows = list(evaluate(d,out,rows,1,model))
    h = seal(out/"second.json",dict(previous=h,rows=rows))
    h = wave(out,d,2,plan_actions(d,rows,"second"),h)
    rows = list(evaluate(d,out,rows,2,model))
    with (out/"cases.jsonl").open("x") as stream:
        for r in rows:
            stream.write(encode(r)+"\n")
    times = [json.loads((out/f"time{i}.json").read_bytes()) for i in (1,2)]
    metrics = summarize(rows,times)
    verdict = release(metrics["all"],len(d["layouts"])*len(d["fixtures"]))
    require(train()[0]==model and load(folder,pin)==model,"changed evidence")
    write(out/"verification.json",dict(design=sha(out/"design.json"),previous=h,cases=sha(out/"cases.jsonl"),
        timing=[sha(out/f"time{i}.json") for i in range(3)],metrics=metrics,release=verdict))
    print(resolve(out),flush=True)
    print(json.dumps(metrics["all"]))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    experiment(parser.parse_args().out)
