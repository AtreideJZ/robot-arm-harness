"""4.1: frozen sampler, separate local updates, one common post-training exam."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from audit_online import read
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
import round_experiment as e
from round_audit import replay
from feedback_policy import (ARMS, CUTS, assign, choose, decide, first, next_action,
                             options, residual)

TRAIN = RESULTS/"phase4-0-train-v10/cases.jsonl"
OLD = RESULTS/"phase4-0-1-v2/final/design.json"
BOUNDS = {"r1":13200000, "r2":13400000, "final":13600000}
PINS = ["8ffba05361ae1eb19b200cb0f329e1b09e9e198d057796693167d9cf9c09c5cc",
        "8e693ddd3b3804d1330e1d6e7ec4ec86b45981b68780da70a510fc3872d13603"]


def sources():
    return {**e.sources(), **{name:sha(HERE/name) for name in
            ("feedback_policy.py","feedback_run.py","audit_online.py","audit_routes.py","demo.py")}}


def manifest():
    require([sha(OLD),sha(TRAIN)] == PINS, "changed history")
    old = read(OLD)
    used = set(old["excluded"]) | {x["start_id"] for x in old["layouts"]}
    require(len(used) == 2256, "missing starts")
    failed = residual(map(json.loads,TRAIN.read_bytes().splitlines()),"layered")
    batches = {}
    for stage,low in BOUNDS.items():
        # The old sampler's train setting returns 120 natural layouts, all others 80.
        layouts = e.sample_layouts("train" if stage=="final" else stage,used,(low,low+200000))
        ids = {x["start_id"] for x in layouts}
        require(len(ids)==len(layouts) and not used.intersection(ids),"start reused")
        batches[stage] = layouts
        used.update(ids)
    return dict(schema="fetch-feedback-4.1", runtime=e.fingerprint(), sources=sources(), pins=PINS,
        layouts=batches, excluded_next=sorted(used), initial_failures=failed, bounds=BOUNDS,
        fixtures=e.FIXTURES, cuts=CUTS, initial="base", reference="all",
        tasks="40 clean per batch. Target equally across failed cells at 0 ms from initial archive "
              "then own updated R1. Empty set falls back to all. Random balanced across 16. "
              "Final 5 per cell, same 120 starts for both paths. No replacements.",
        update="One edit per round from current version. Positive fresh gains at 0 ms and zero "
               "paired losses vs incumbent and original at both views. Rank by gains 0 then 38, "
               "then fewer trials and reads across views, then option order. Otherwise retain.",
        primary="Controlled placement on last reset trial at 0 ms. 38 ms is paired secondary. "
                "Compare on common final only. Win requires strict paired improvement at 0 ms "
                "without losses at either view. Equal 0 ms counts tie.",
        release="Opt-in only if both increments, total and comparison to inspect_all each strictly "
                "improve both views without any paired or original losses. Never change defaults.",
        budget="N original, up to 2N verifications per policy/view. Shared execution cap 4N per "
               "batch across all candidates and both views. Replay and clean prefix audits separate.")


def checkpoint(path, data, run):
    if run:
        write(path,data)
    require(encode(read(path)) == encode(data), "mismatch: "+str(path))
    return sha(path)


def diagnose(d,folder):
    for layout,block in zip(d["layouts"],archive(folder/"wave0.jsonl.gz"),strict=True):
        name = layout["name"]
        trial = block["runs"][name]["none"]
        fixture = d["fixtures"][name]
        e.audit_arm(trial,trial,fixture,"none")
        early = len(trial["events"]) < fixture.get("step",0)
        for p in (0,38):
            answer = e.submit(e.as_delay(trial),{} if early else fixture,p)
            q = answer["input"]
            req = {m:first(q,m,p) for m in d["modes"]}
            yield dict(seed=layout["seed"],name=name,phase=p,**answer,early=early,
                       mm=e.position(encode(q)),requests=req,first={m:u["first"] for m,u in req.items()})


def review(r, trials):
    records = {}
    for m,req in r["requests"].items():
        trial = trials[req["first"]]
        if not req["review"]:
            records[m] = dict(path="legacy",action=None)
            continue
        stopped = req["inherited"]=="stopped"
        if not stopped:
            require(trial["trace"][67]["stage"]=="release","release changed")
        receipt = dict(mm=None if stopped else sum(trial["trace"][66]["observation"][9:11])*500,
                       mismatch=any(v["observed"]!=event["driver"] for event in trial["events"][:66]
                                    for v in event["reads"]))
        action = next_action(r["input"],m,req,receipt)
        records[m] = dict(path="stop" if stopped else "review",action=action,receipt=receipt)
    return dict(r,records=records,second={m:t["action"] for m,t in records.items()})


def wave(folder,d,i,requests,previous,run):
    count = sum(len(a) for g in requests.values() for a in g.values())
    allowed = ({"none"},{"none","dense"},{"fast"})[i]
    require(count <= len(d["layouts"])*len(allowed) and
            all(set(a)<=allowed for g in requests.values() for a in g.values()),"over budget")
    if run:
        e.run_wave(folder,d,i,requests,previous)
    plan = folder/f"wave{i}.json"
    log = folder/f"wave{i}.jsonl.gz"
    checkpoint(plan,dict(previous=previous,requests=requests),False)
    h = checkpoint(folder/f"wave{i}-receipt.json",dict(plan=sha(plan),raw=sha(log),count=count),False)
    return h,count


def checked(folder,d,plans,upto):
    logs = [archive(folder/f"wave{i}.jsonl.gz") for i in range(upto+1)]
    for layout,*blocks in zip(d["layouts"],*logs,strict=True):
        seed,name = layout["seed"], layout["name"]
        for b,plan in zip(blocks,plans,strict=True):
            require(b["seed"]==seed and {k:sorted(a) for k,a in b["runs"].items()}==plan[str(seed)],
                    "unexpected trial")
        base = blocks[0]["runs"][name]["none"]
        fixture = d["fixtures"][name]
        for action,trial in blocks[-1]["runs"].get(name,{}).items():
            e.audit_arm(trial,base,fixture,action)
        yield layout,fixture,blocks


def batch(folder,d,run,physical):
    if run:
        folder.mkdir()
    h = checkpoint(folder/"design.json",d,run)
    plans = [{str(x["seed"]):{x["name"]:["none"]} for x in d["layouts"]}]
    h,n0 = wave(folder,d,0,plans[0],h,run)
    initial = list(diagnose(d,folder))
    h = checkpoint(folder/"first.json",dict(previous=h,rows=initial),run)
    plans.append(e.plan_actions(d,initial,"first"))
    h,n1 = wave(folder,d,1,plans[1],h,run)
    revised = []
    for i,(layout,_,blocks) in enumerate(checked(folder,d,plans,1)):
        for r in initial[2*i:2*i+2]:
            revised.append(review(r,blocks[1]["runs"][layout["name"]]))
    h = checkpoint(folder/"second.json",dict(previous=h,rows=revised),run)
    plans.append(e.plan_actions(d,revised,"second"))
    h,n2 = wave(folder,d,2,plans[2],h,run)
    cases = []
    for i,(layout,_,blocks) in enumerate(checked(folder,d,plans,2)):
        base,firsts,last = [b["runs"].get(layout["name"],{}) for b in blocks]
        for r in revised[2*i:2*i+2]:
            cases.append(dict(e.grade_row(r,base["none"],firsts,last),early=r["early"]))
    path = folder/"cases.jsonl"
    lines = "".join(encode(r)+"\n" for r in cases)
    if run:
        with path.open("x",encoding="utf8") as stream:
            stream.write(lines)
    require(lines==path.read_text(encoding="utf8") and len(cases)==2*n0,"case drift")
    summary = dict(design=sha(folder/"design.json"), previous=h, cases=sha(path), waves=[n0,n1,n2],
                   physical=n0+n1+n2, early=sum(r["early"] for r in cases)//2)
    if d["stage"]!="final":
        summary["update"] = choose([dict(phase=r["phase"],original=r["original"],metrics=r["metrics"])
                                    for r in cases],d["current"])
        summary["remaining"] = residual(cases,summary["update"]["selected"])
    grade = checkpoint(folder/"verification.json",summary,run)
    if run or physical:
        with ProcessPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(replay,checked(folder,d,plans,2)))
        require(list(map(sum,zip(*results)))==[summary["physical"],n0-40],"replay incomplete")
    audit = dict(verification=grade,episodes=summary["physical"],prefix_checks=n0-40,exact=True)
    proof = checkpoint(folder/"audit.json",audit,run)
    print(folder.name,summary["waves"],summary.get("update",{}).get("selected"),"verified",flush=True)
    return cases,summary,proof


def experiment(root,run=False,physical=False):
    if run:
        root.mkdir(parents=True)
    spec = manifest()
    pin = checkpoint(root/"manifest.json",spec,run)
    paths = {a:[] for a in ARMS}
    remaining = {a:spec["initial_failures"] for a in ARMS}
    proofs = {}
    def collect(stage,arm,current,modes,failures,parents):
        key = stage if stage=="final" else stage+"-"+arm
        require(sources()==spec["sources"] and sha(root/"manifest.json")==pin,"freeze changed")
        d = dict(manifest=pin,stage=stage,arm=arm,current=current,modes=modes,parents=parents,
                 fixtures=e.FIXTURES,sources=e.sources(),failures=failures,
                 layouts=assign(spec["layouts"][stage],stage,arm,failures))
        cases,summary,proofs[key] = batch(root/key,d,run,physical)
        return cases,summary
    for stage in ("r1","r2"):
        for arm in ARMS:
            v = paths[arm][-1] if paths[arm] else "base"
            parents = {} if stage=="r1" else {arm:proofs["r1-"+arm]}
            _,s = collect(stage,arm,v,options(v),remaining[arm],parents)
            paths[arm].append(s["update"]["selected"])
            remaining[arm] = s["remaining"]
    frozen = checkpoint(root/"versions.json",dict(paths=paths,proofs=dict(proofs),manifest=pin),run)
    modes = sorted({"base","all",*paths["targeted"],*paths["random"]})
    final,_ = collect("final","common",None,modes,{},dict(versions=frozen))
    result = dict(decide(final,paths),versions=frozen,proofs=proofs)
    require(sources()==spec["sources"] and sha(root/"versions.json")==frozen,"version changed")
    checkpoint(root/"assessment.json",result,run)
    print("Common holdout",result["winners"],paths,flush=True)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["run","verify","replay"])
    p.add_argument("root",type=Path)
    args = p.parse_args()
    experiment(args.root,args.action=="run",args.action=="replay")
