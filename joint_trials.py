"""Frozen 3.6.6 test. Share identical physical requests only within a wave."""
import argparse
from collections import Counter
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import arm
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
from harness.experience import fingerprint, identifier
from joint_diagnosis import FEATURES, PRIOR, decide, records
from memory_trials import wave, sources
from second_agent import choose, feedback
from second_trials import baseline_rows, evaluate_wave, measure, plan_actions, seal
from verify_grade import audit_arm

MODES = (*FEATURES,"adaptive","direct_adaptive")
DEV = RESULTS/"phase3-6-6-dev"
PIN = "b779e5e1210c8d73ae5bd45d07359bdf372e0ee089679747c51c1e87305ef16f"
TIMES = (0,8,22,30,32,34,36)


def frozen():
    v = json.loads((DEV/"verification.json").read_bytes())
    require(sha(DEV/"verification.json")==PIN and v["advance"] and
            all(sha(DEV/k)==h for k,h in v["hashes"].items()),"unverified model")
    src = json.loads((DEV/"design.json").read_bytes())
    require(src["sources"]==records()[0] and src["code"]==sha(HERE/"joint_diagnosis.py"),"stale model")
    return json.loads((DEV/"candidate.json").read_bytes())


def layouts(excluded):
    used, chosen = set(excluded), []
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(6600000,6610000):
            obs,_ = env.reset(seed=seed)
            start,goal = obs["achieved_goal"],obs["desired_goal"]
            xy = start[:2].tolist()
            key = identifier(xy)
            if key in used or abs(start[2]-goal[2])>.001 or dist(xy,goal[:2])<.10:
                continue
            used.add(key)
            chosen.append(dict(seed=seed,reset_xy=xy,start_id=key,goal_xy=None,goal_xyz=goal.tolist()))
            if len(chosen)==12:
                return chosen
    raise ValueError("incomplete batch")


def design():
    prev = json.loads((PRIOR/"design.json").read_bytes())
    excluded = set(prev["excluded"]) | {l["start_id"] for l in prev["layouts"]}
    require(len(excluded)==712 and fingerprint()==prev["runtime"],"history mismatch")
    fixtures = {k:prev["fixtures"][k] for k in ("clean","slide","soft64","send66")}
    known = set()
    for plan in ("3-archive-plan","3-fresh-plan","4-check","5-check"):
        old = json.loads((RESULTS/("phase3-6-"+plan)/"design.json").read_bytes())
        known.update((f["step"],f["at"]) for f in old["fixtures"].values() if "at" in f)
    strata = {k:"control" for k in fixtures}
    for i in range(61,67):
        for ms in TIMES:
            k = f"s{i}t{ms}"
            fixtures[k] = dict(step=i,at=ms)
            strata[k] = ("repeat" if (i,ms) in known else
                         "recombined" if any(t==ms for _,t in known) else "unseen_ms")
    return dict(sources=sources(),joint_sources={k:sha(HERE/k) for k in ("joint_diagnosis.py","joint_trials.py")},
                runtime=fingerprint(),pin=PIN,models=frozen(),layouts=layouts(excluded),excluded=sorted(excluded),
                fixtures=fixtures,strata=strata,modes=MODES,phases=[0,38],max_verifications=2,
                primary="38 ms: unseen step/time pairs (recombined + unseen_ms), errors = extra + miss. "
                        "Also stratify by truly unseen milliseconds, repeated pairs, controls, and all. "
                        "0 ms is a separate robustness view. No best-of, count every requested trial and read.",
                release="Keep adaptive unless fewer novel errors vs each single feature, no loss vs any arm "
                        "or original at either phase, complete coverage and Pareto improvement in total "
                        "trials and reads vs adaptive and direct_adaptive when tied on quality at 38 ms.")


def first(r,models):
    q = encode(r["input"])
    a = r["proposal"]["action"]
    return dict(**{m:decide(models[m],q) for m in FEATURES},adaptive=a,
                direct_adaptive="fast" if a=="target" else a)


def follow(rows,d,out):
    index = {}
    for r in rows:
        index.setdefault(r["seed"],[]).append(r)
    for b,c in zip(archive(out/"wave0.jsonl.gz"),archive(out/"wave1.jsonl.gz"),strict=True):
        require(b["seed"]==c["seed"],"layout mismatch")
        cache = {}
        for r in index[b["seed"]]:
            k = r["name"]
            if k not in cache:
                cache[k] = {}
                for a,t in c["runs"][k].items():
                    audit_arm(t,b["runs"][k]["none"],d["fixtures"][k],a)
                    cache[k][a] = measure(t)
            records = {}
            for m,a in r["first"].items():
                s = feedback(r["input"],a,cache[k][a])
                records[m] = dict(feedback=json.loads(s),decision=choose("adaptive",s))
            yield dict(**r,records=records,second={m:v["decision"]["action"] for m,v in records.items()})


def summarize(rows,d,times):
    result = {}
    for r in rows:
        p = str(r["phase"])
        category = d["strata"][r["name"]]
        scopes = ["all",category]+(["novel"] if category in ("unseen_ms","recombined") else [])
        ref = r["records"]["adaptive"]["feedback"]
        eligible = ref["action"]=="target"
        need = eligible and not ref["controlled"] and r["records"]["direct_adaptive"]["feedback"]["controlled"]
        for scope in scopes:
            table = result.setdefault(scope,{}).setdefault(p,{m:Counter() for m in MODES})
            for m,v in r["metrics"].items():
                fast = v["steps"][0]=="fast"
                elapsed = sum(times[i][str(r["seed"])][r["name"]][a] for i,a in enumerate(v["steps"]))
                table[m].update(n=1,eligible=int(eligible),trials=len(v["steps"]),reads=v["reads"],
                       ns=elapsed,controlled=int(v["controlled"]),touch=int(v["touch"]),
                       miss=int(need and not fast),extra=int(fast and not need),errors=int(fast!=need),
                       hit=int(fast and need),loss=int(v["controlled"] and not r["metrics"]["joint"]["controlled"]),
                       regression=int(r["original"]["controlled"] and not v["controlled"]))
    return result


def release(summary,expected):
    reasons = []
    for phase,t in summary["all"].items():
        if t["joint"]["n"]!=expected or t["joint"]["regression"] or any(v["loss"] for v in t.values()):
            reasons.append("coverage_or_loss_"+phase)
    t = summary["novel"]["38"]
    for m in ("opening","step"):
        if t["joint"]["errors"]>=t[m]["errors"]:
            reasons.append("no_error_reduction_vs_"+m)
    t = summary["all"]["38"]
    x = t["joint"]
    for m in ("adaptive","direct_adaptive"):
        y = t[m]
        if x["controlled"]<=y["controlled"] and not (
            x["reads"]<=y["reads"] and x["trials"]<=y["trials"] and
            (x["reads"]<y["reads"] or x["trials"]<y["trials"])):
            reasons.append("no_dominance_vs_"+m)
    return dict(active="adaptive" if reasons else "joint",fallback="adaptive",reasons=reasons)


def experiment(out):
    out.mkdir(parents=True,exist_ok=False)
    d = design()
    h = seal(out/"design.json",d)
    zero = {str(l["seed"]):{k:["none"] for k in d["fixtures"]} for l in d["layouts"]}
    h = wave(out,d,0,zero,h)
    rows,skipped = baseline_rows(d,out)
    for r in rows:
        r["first"] = first(r,d["models"])
    h = seal(out/"first.json",dict(previous=h,rows=rows,skipped=skipped))
    h = wave(out,d,1,plan_actions(d,rows,"first"),h)
    rows = list(follow(rows,d,out))
    h = seal(out/"second.json",dict(previous=h,rows=rows))
    h = wave(out,d,2,plan_actions(d,rows,"second"),h)
    rows = list(evaluate_wave(d,out,rows,2))
    with (out/"cases.jsonl").open("x") as stream:
        for r in rows:
            stream.write(encode(r)+"\n")
    require(all(sha(HERE/k)==v for k,v in d["joint_sources"].items()) and d["models"]==frozen(),"model drift")
    times = [json.loads((out/f"time{i}.json").read_bytes()) for i in (1,2)]
    s = summarize(rows,d,times)
    verdict = release(s,len(d["layouts"])*len(d["fixtures"]))
    write(out/"verification.json",dict(design=sha(out/"design.json"),previous=h,cases=sha(out/"cases.jsonl"),
        timing=[sha(out/f"time{i}.json") for i in range(3)],metrics=s,release=verdict))
    print(verdict)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    experiment(p.parse_args().out)
