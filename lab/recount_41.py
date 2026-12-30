"""Independent stdlib checks of physical placement, accounting and update choices."""
import argparse
from collections import Counter
from hashlib import sha256
import gzip
import json
from math import dist
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check(ok, label):
    if not ok:
        raise ValueError(label)


def grade(t):
    ticks,events = t["ticks"],t["events"]
    controlled = (t["success"] and len(events)>=69 and len(ticks)>=180
                  and not any(x[2] for x in ticks[:120])
                  and all(x[1]==2 for x in ticks[115:120])
                  and dist(t["trace"][66]["block"],t["trace"][66]["goal"])<=.025
                  and all(e["stage"]=="release" and e["sent"][3]==1
                          and all(a==e["driver"] for a in e["applied"]) for e in events[66:69])
                  and all(x[1]==0 for x in ticks[175:180]) and t["trace"][69]["table"])
    return bool(controlled),sum(len(e["reads"]) for e in events)


def count(folder,manifest,proof):
    d,v,a = (read(folder/k) for k in ("design.json","verification.json","audit.json"))
    stage = d["stage"]
    n = 120 if stage=="final" else 80
    check(digest(folder/"audit.json")==proof and a["verification"]==digest(folder/"verification.json")
          and a["exact"] and a["prefix_checks"]==n-40 and v["design"]==digest(folder/"design.json")
          and v["cases"]==digest(folder/"cases.jsonl"), "bindings")
    layouts = d["layouts"]
    check([{k:v for k,v in x.items() if k!="name"} for x in layouts]==manifest["layouts"][stage],
          "layout drift")
    cells = Counter(x["name"] for x in layouts)
    check(len(layouts)==n and cells.pop("clean")==40 and
          all(x["name"]=="clean" for x in layouts[-40:]),"clean controls")
    expected = (set(d["failures"]) if d["arm"]=="targeted" and d["failures"]
                else set(manifest["fixtures"])-{"clean"})
    check(set(cells)==expected and max(cells.values())-min(cells.values())<=1,"unbalanced")
    rows = list(map(json.loads,(folder/"cases.jsonl").read_bytes().splitlines()))
    check([(r["seed"],r["phase"],r["name"]) for r in rows]==
          [(x["seed"],p,x["name"]) for x in layouts for p in (0,38)],"incomplete")
    data = {}
    waves = []
    for i in range(3):
        gz = folder/f"wave{i}.jsonl.gz"
        receipt = read(folder/f"wave{i}-receipt.json")
        check(receipt["raw"]==digest(gz) and receipt["plan"]==digest(folder/f"wave{i}.json"),"receipt")
        actual = {}
        with gzip.open(gz) as stream:
            for line in stream:
                packet = json.loads(line)
                for cell,trials in packet["runs"].items():
                    for action,t in trials.items():
                        key = packet["seed"],cell,action
                        check(key not in actual,"duplicate run")
                        actual[key] = grade(t)
        wanted = {(r["seed"],r["name"],step) for r in rows for m in d["modes"]
                  for j,step in enumerate(["none"]+r["metrics"][m]["steps"]) if j==i}
        check(actual.keys()==wanted and len(actual)==receipt["count"],"branch count")
        waves.append(len(actual))
        data[i] = actual
    check(waves==v["waves"] and sum(waves)==v["physical"]==a["episodes"]<=4*n,"physical budget")
    stats = {m:{str(p):Counter() for p in (0,38)} for m in d["modes"]}
    for r in rows:
        key = r["seed"],r["name"]
        raw = data[0][key+("none",)][0]
        check(raw==r["original"]["controlled"],"original")
        for m in d["modes"]:
            val = r["metrics"][m]
            runs = [data[i][key+(action,)] for i,action in enumerate(val["steps"],1)]
            ok,reads = runs[-1][0],sum(x[1] for x in runs)
            check(1<=len(runs)<=2 and val["controlled"]==ok and val["reads"]==reads,"placement")
            base = r["metrics"][d["current"] or "base"]["controlled"]
            stats[m][str(r["phase"])].update(n=1,before=int(base),controlled=int(ok),
                gained=int(ok and not base),lost=int(base and not ok),original_lost=int(raw and not ok),
                executions=1+len(runs),reads=reads)
    picked = None
    if stage!="final":
        check(stats==v["update"]["metrics"],"scores")
        ranking = []
        for j,m in enumerate(d["modes"]):
            x,y = stats[m].values()
            if x["gained"]>0 and all(s["lost"]==s["original_lost"]==0 for s in (x,y)):
                ranking.append((-x["gained"],-y["gained"],x["executions"]+y["executions"],
                                x["reads"]+y["reads"],j,m))
        picked = min(ranking)[-1] if ranking else d["current"]
        check(picked==v["update"]["selected"],"update")
        remaining = Counter(r["name"] for r in rows if r["phase"]==0 and r["name"]!="clean"
                            and not r["metrics"][picked]["controlled"])
        check(remaining==v["remaining"],"residual")
    return dict(waves=waves, cells=dict(cells), physical=sum(waves), prefix=n-40, early=v["early"],
                selected=picked,stats=stats),rows


def recount(root):
    spec,result = read(root/"manifest.json"),read(root/"assessment.json")
    prev = read(root.parent/"phase4-0-1-v2/final/design.json")
    seen = set(prev["excluded"])|{x["start_id"] for x in prev["layouts"]}
    check(len(seen)==2256,"history")
    batches = {}
    paths = {"targeted":[],"random":[]}
    for stage in ("r1","r2","final"):
        for x in spec["layouts"][stage]:
            check(x["start_id"] not in seen,"start reuse")
            seen.add(x["start_id"])
        for arm in (["common"] if stage=="final" else paths):
            key = stage if stage=="final" else stage+"-"+arm
            folder = root/key
            d = read(folder/"design.json")
            check(d["manifest"]==digest(root/"manifest.json") and (stage,arm)==(d["stage"],d["arm"]),"arm")
            batches[key],rows = count(folder,spec,result["proofs"][key])
            if stage!="final":
                failures = spec["initial_failures"] if stage=="r1" else read(
                    root/("r1-"+arm)/"verification.json")["remaining"]
                check(d["failures"]==failures and d["current"]==(paths[arm] or ["base"])[-1],"lineage")
                paths[arm].append(batches[key]["selected"])
    check(len(seen)==2536 and sorted(seen)==spec["excluded_next"] and
          paths==read(root/"versions.json")["paths"] and digest(root/"versions.json")==result["versions"],
          "frozen versions")
    def verify_pair(start,end,pair):
        good = True
        for phase in ("0","38"):
            s = pair[phase]
            part = [r["metrics"] for r in rows if str(r["phase"])==phase]
            wins = sum(not r[start]["controlled"] and r[end]["controlled"] for r in part)
            losses = sum(r[start]["controlled"] and not r[end]["controlled"] for r in part)
            stats = dict(batches["final"]["stats"][end][phase])
            stats.update(before=sum(r[start]["controlled"] for r in part),gained=wins,lost=losses)
            check(s==stats,"final comparison")
            good &= wins>0 and losses==s["original_lost"]==0
        return good
    for arm,(one,two) in paths.items():
        t = result["arms"][arm]
        ok = [verify_pair(start,end,t["measures"][k]) for start,end,k in (
            ("base",one,"r1"),(one,two,"r2"),("base",two,"overall"),("all",two,"vs_401"))]
        check(t["opt_in"]==all(ok),"decision")
    for i,head in enumerate(result["targeted_vs_random"]):
        verify_pair(paths["random"][i],paths["targeted"][i],head)
        x,y = head.values()
        verdict = ("tie" if x["gained"]==x["lost"] else "targeted" if x["lost"]==y["lost"]==0
                   else "random" if x["gained"]==y["gained"]==0 else "mixed")
        check(verdict==result["winners"][i],"verdict")
    return dict(batches=batches,paths=paths,physical=sum(b["physical"] for b in batches.values()),
                prefixes=sum(b["prefix"] for b in batches.values()),excluded_next=len(seen),
                decision=digest(root/"assessment.json"))


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--save",action="store_true")
    args = p.parse_args()
    result = recount(args.root)
    path = args.root/"recount.json"
    if args.save:
        with path.open("x") as stream:
            json.dump(result,stream,indent=2)
    check(result==read(path),"saved recount differs")
    print({k:v for k,v in result.items() if k!="batches"})
