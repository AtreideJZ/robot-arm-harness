"""3.6.6. Leave entire perturbation timings out across archives. No new runs here."""
import argparse
from collections import Counter
import json
from pathlib import Path

from blind_data import HERE, RESULTS, encode, require, sha, write
from diagnosis_memory import opening, fit
from verify_agent import propose

BATCHES = (("4-archive","3-archive-plan"), ("4-fresh","3-fresh-plan"),
           ("4-check","4-check"), ("5-check","5-check"))
FEATURES = ("step","opening","joint")
GROUPS = ("timing","milliseconds","step")
SLOPES = tuple(range(-30,31,5))  # units of 0.1 mm per remaining step
PRIOR = RESULTS/"phase3-6-5-check"


def records():
    sources, rows, seen = {}, [], set()
    for batch,plan in BATCHES:
        folder = RESULTS/("phase3-6-"+batch)
        design = RESULTS/("phase3-6-"+plan)/"design.json"
        cases = folder/"cases.jsonl"
        for p in (cases,design):
            sources[p.relative_to(RESULTS).as_posix()] = sha(p)
        require(sha(cases)==json.loads((folder/"verification.json").read_bytes())["cases"],"grade drift")
        d = json.loads(design.read_bytes())
        for r in map(json.loads,cases.read_bytes().splitlines()):
            q = r["input"]
            if r["phase"]!=38 or propose(encode(q))["action"]!="target":
                continue
            f = d["fixtures"][r["name"]]
            require(q["at_step"]==f["step"],"diagnosis step mismatch")
            key = r["seed"],f["step"],f["at"]
            require(key not in seen, "duplicate pair")
            seen.add(key)
            base = r["records"]["adaptive"]["feedback"]
            fast = r["metrics"]["direct_adaptive" if batch=="5-check" else "direct"]
            a = r["metrics"]["adaptive"]
            require(base["action"]=="target" and fast["steps"]==["fast"] and
                    a["steps"]==(["target"] if base["controlled"] else ["target","fast"]),
                    "incomplete comparison")
            rows.append(dict(seed=r["seed"],batch=batch,name=r["name"],step=q["at_step"],
                             ms=f["at"],delta=opening(q),base=base["controlled"],fast=fast["controlled"],
                             adaptive=a["controlled"],slow_reads=a["reads"],fast_reads=fast["reads"]))
    return sources,rows


def learn(rows,feature):
    """Fit lower bound on opening adjusted for progress, common upper bound on raw opening."""
    require(feature in FEATURES,"unknown representation")
    if feature!="joint":
        rule = fit([dict(r,delta=r["step"]) for r in rows] if feature=="step" else rows)
        return dict(feature=feature,rule=rule,slope=0)
    best = None
    # Upper bound captures large end-of-step openings where ordinary write-time
    # correction already suffices. Learn both bounds without consulting held labels.
    for slope in SLOPES:
        adjusted = [r["delta"]-slope*(66-r["step"]) for r in rows]
        xs = sorted(set(adjusted))
        ys = sorted({r["delta"] for r in rows})
        for i,x in enumerate(xs):
            lo = (x+xs[i-1])/2 if i else x
            bins = {}
            for v,r in zip(adjusted,rows):
                if v>=lo:
                    bins.setdefault(r["delta"],[]).append(r)
            seeds = set()
            wins = n = loss = 0
            for j,y in enumerate(ys):
                if y not in bins:
                    continue
                for r in bins[y]:
                    n+=1
                    if r["fast"] and not r["base"]:
                        seeds.add(r["seed"])
                        wins+=1
                    loss+=r["base"] and not r["fast"]
                score = 2*wins-n
                if loss or len(seeds)<4 or score<=0:
                    continue
                hi = (y+ys[j+1])/2 if j+1<len(ys) else y
                rank = (score,-n,-abs(slope),x-y,-x)
                if best is None or rank>best[0]:
                    best = rank,dict(feature=feature,slope=slope,
                                     rule=dict(lo=lo,hi=hi,wins=wins,support=n,score=score))
    return best[1] if best else dict(feature=feature,slope=0,rule=None)


def predict(model,step,delta):
    require(type(step) is int and 61<=step<=66 and type(delta) is int,"bad features")
    rule = model["rule"]
    if rule is None:
        return False
    v = step if model["feature"]=="step" else delta
    return rule["lo"]+model["slope"]*(66-step)<=v<=rule["hi"]


def decide(model,snapshot):
    a = propose(snapshot)["action"]
    if a!="target":
        return a
    q = json.loads(snapshot)
    return "fast" if predict(model,q["at_step"],opening(q)) else "target"


def group(r,axis):
    require(axis in GROUPS,"unknown holdout")
    return {"timing":(r["step"],r["ms"]),"milliseconds":(r["ms"],),"step":(r["step"],)}[axis]


def folds(rows,axis):
    for g in sorted({group(r,axis) for r in rows}):
        train = [r for r in rows if group(r,axis)!=g]
        test = [i for i,r in enumerate(rows) if group(r,axis)==g]
        yield dict(group=list(g),n_train=len(train),test=test,
                   models={m:learn(train,m) for m in FEATURES})


def cross(rows,axis):
    parts = list(folds(rows,axis))
    scores = {m:Counter() for m in (*FEATURES,"adaptive","direct_adaptive")}
    choices = [None]*len(rows)
    for fold in parts:
        for i in fold["test"]:
            r = rows[i]
            require(choices[i] is None,"overlap")
            choices[i] = {m:predict(v,r["step"],r["delta"]) for m,v in fold["models"].items()}
            need = r["fast"] and not r["base"]
            for m,fast in dict(**choices[i],adaptive=False,direct_adaptive=True).items():
                ok = r["fast"] if fast else r["adaptive"]
                scores[m].update(n=1,controlled=int(ok),errors=int(fast!=need),extra=int(fast and not need),
                                 miss=int(not fast and need),hit=int(fast and need),
                                 trials=1+int(not fast and not r["base"]),
                                 reads=r["fast_reads"] if fast else r["slow_reads"])
    require(all(choices),"incomplete folds")
    return dict(parts=parts,scores=scores,choices=choices)


def develop(out):
    out.mkdir(parents=True,exist_ok=False)
    sources,rows = records()
    require(len(rows)==413 and len({r["seed"] for r in rows})==52,"missing history")
    design = dict(sources=sources,code=sha(Path(__file__)),groups=GROUPS,slopes=SLOPES,
        primary="Leave each (step,ms) out across all layouts and batches. "
                "New confirmation only if joint reduces extra + missed accelerations vs both "
                "single features at equal or better final quality. Also report ms-only and step-only holdouts.",
        target="fast passes and ordinary correction fails; adaptive fallback retained",
        inputs="visible conflict step and opening change only; no fixture, time or seed")
    write(out/"design.json",design)
    write(out/"pairs.json",rows)
    groups = {axis:cross(rows,axis) for axis in GROUPS}
    t = groups["timing"]["scores"]
    advance = all(t["joint"]["errors"]<t[m]["errors"] and
                  t["joint"]["controlled"]>=t[m]["controlled"] for m in FEATURES[:2])
    models = {m:learn(rows,m) for m in FEATURES}
    write(out/"folds.json",groups)
    write(out/"candidate.json",models)
    write(out/"verification.json",dict(advance=advance,scores={k:v["scores"] for k,v in groups.items()},
          hashes={k:sha(out/k) for k in ("design.json","pairs.json","folds.json","candidate.json")}))
    for axis,g in groups.items():
        print(axis,{k:(v["errors"],v["extra"],v["miss"],v["trials"],v["reads"]) for k,v in g["scores"].items()})
    print(models,advance)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    develop(parser.parse_args().out)
