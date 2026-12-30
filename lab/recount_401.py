"""Independent standard-library reconstruction of the 4.0.1 comparisons from paired cases."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def batch(root, name, manifest):
    f = root/name
    d = read(f/"design.json")
    v = read(f/"verification.json")
    audit = read(f/"audit.json")
    check(digest(f/"design.json") == v["design"] == manifest["designs"][name] ==
          digest(root/"protocol"/name/"design.json"), "design")
    check(digest(f/"cases.jsonl") == v["cases"] and not v["skipped"], "cases")
    check(audit["grade"] == digest(f/"verification.json") and audit["exact"], "audit")
    check(all(digest(f/path) == h for path,h in audit["files"].items()), "raw data")
    c = d["contract"]
    check(c["per_arm_budget"] == 240 and c["selected_verification_cap"] == 160 and
          c["shared_physical_cap"] == 320 and c["original"] == 80, "budget limits")
    old, new = d["modes"]
    check((old,new) == (("layered","visible_plus") if name.startswith("r1") else
                        ("layered" if name=="final" else "visible_plus", "inspect_all")), "policy pair")
    layouts = d["layouts"]
    expected = {(x["seed"], x["name"], p) for x in layouts for p in (0,38)}
    check(len(layouts) == len({x["start_id"] for x in layouts}) == 80
          and sum(x["name"] == "clean" for x in layouts)==40, "allocation")
    data = [json.loads(s) for s in (f/"cases.jsonl").read_bytes().splitlines()]
    check({(x["seed"], x["name"], x["phase"]) for x in data} == expected and len(data)==160, "coverage")
    counts = []
    for i in range(3):
        receipt = read(f/f"wave{i}-receipt.json")
        plan = read(f/f"wave{i}.json")["requests"]
        actual = {(s,k,a) for s,g in plan.items() for k,actions in g.items() for a in actions}
        wanted = {(str(x["seed"]), x["name"], action) for x in data
                  for m in (old,new) for j,action in enumerate(["none"]+x["metrics"][m]["steps"]) if i==j}
        check(actual==wanted and len(actual)==receipt["count"], "wave plan")
        counts.append(len(actual))
    check(sum(counts)==audit["episodes"]==v["costs"]["physical"]<=320 and audit["prefix_checks"]==40,
          "physical execution budget")
    views = {}
    cells = set(d["rule"]["risky_cells"])
    for phase in (0,38):
        subset = [x for x in data if x["phase"]==phase]
        by_mode = {}
        for mode in (old,new):
            stats = Counter()
            for x in subset:
                y = x["metrics"][mode]
                b = x["metrics"][old]["controlled"]
                ok = y["controlled"]
                check(1<=len(y["steps"])<=2,"individual cap")
                stats.update(controlled=int(ok), gained=int(ok and not b), lost=int(b and not ok),
                             original_lost=int(x["original"]["controlled"] and not ok),
                             reads=y["reads"],trials=len(y["steps"]),success=int(y["success"]))
            check(all(v["metrics"][mode][str(phase)][k]==n for k,n in stats.items()), "recomputed metrics")
            check(80+stats["trials"]==v["costs"]["original_plus_verification"][mode][str(phase)]<=240,
                  "per-view cap")
            by_mode[mode] = dict(stats)
        missing = [x["seed"] for x in subset if x["name"]!="clean" and x["original"]["steps"]<66]
        check(missing==v["costs"]["unexposed"],"unexposed")
        views[str(phase)] = by_mode
    return dict(modes=[old,new], selected_cases=sum(x["name"] in cells for x in layouts),
                unexposed=missing, waves=counts, physical=sum(counts), prefix=audit["prefix_checks"],
                views=views, grade=digest(f/"verification.json"), audit=digest(f/"audit.json"))


def recount(root):
    manifest = read(root/"manifest.json")
    prev = root.parent/"phase4-0-budget-v2-final"/"design.json"
    check(digest(prev)==manifest["history"], "history changed")
    past = read(prev)
    seen = set(past["excluded"]) | {x["start_id"] for x in past["layouts"]}
    for path in (root.parent/"phase4-0-1/protocol").glob("*/design.json"):
        seen.update(x["start_id"] for x in read(path)["layouts"])
    check(len(seen)==2016, "history coverage")
    batches, cards = {}, []
    for split in ("r1","r2","final"):
        names = ["final"] if split=="final" else [split+"-targeted",split+"-random"]
        common = None
        for name in names:
            d = read(root/name/"design.json")
            starts = [(x["start_id"],x["seed"],x["goal_xyz"],x["name"]=="clean") for x in d["layouts"]]
            check(set(d["excluded"]) == seen and not {x[0] for x in starts} & seen, "start reuse")
            check(common is None or common == starts, "unpaired layouts")
            common = starts
            batches[name] = batch(root,name,manifest)
        seen.update(x[0] for x in common)
        if split!="final":
            n, phase = (1,"38") if split=="r1" else (2,"0")
            path = root/(split+"-comparison")/"comparison.json"
            comp = read(path)
            check(comp["round"]==n and comp["manifest"]==digest(root/"manifest.json"), "round")
            gains, losses = [], 0
            for arm,name in zip(("targeted","random"),names):
                b = batches[name]
                m = b["modes"][1]
                y = b["views"][phase][m]
                check(all(comp[arm][k]==v for k,v in y.items()), "comparison totals")
                check(comp["evidence"][arm]=={k:b[k] for k in ("grade","audit")}, "comparison inputs")
                gains.append(y["gained"])
                losses += sum(z[m]["lost"]+z[m]["original_lost"] for z in b["views"].values())
            check(comp["passed"] and gains[0]>gains[1] and losses==0, "comparison gate")
            cards.append(digest(path))
    check(len(seen)==2256, "excluded count")
    final = batches["final"]
    release = read(root/"release/assessment.json")
    check(release["evidence"]==dict(comparisons=cards,final=final["grade"]), "release inputs")
    accept = all(x["inspect_all"]["gained"]>0 and not x["inspect_all"]["lost"]
                 and not x["inspect_all"]["original_lost"] for x in final["views"].values())
    check(release["accepted"] == accept and release["candidate"]=="inspect_all", "release gate")
    return dict(manifest=digest(root/"manifest.json"),batches=batches,accepted=accept,
                physical=sum(x["physical"] for x in batches.values()), excluded_count=len(seen),
                prefix=sum(x["prefix"] for x in batches.values()))


if __name__=="__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root",type=Path)
    ap.add_argument("--out",type=Path)
    args = ap.parse_args()
    output = json.dumps(recount(args.root),indent=2)
    if args.out:
        with args.out.open("x", encoding="utf8") as file:
            print(output,file=file)
    else:
        print(output)
