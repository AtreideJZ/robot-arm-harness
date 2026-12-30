"""3.6.8. Select an existing review process using only the verified public diagnosis."""
from collections import Counter
import json
from pathlib import Path

from blind_data import HERE, RESULTS, encode, require, sha, write
from release_probe import position, plan, follow

PREV = RESULTS/"phase3-6-7-check"
PINS = {"design.json":"36cc2affda5308864b277155c14be0c00036661a82f6001be095104ee9579629",
        "cases.jsonl":"6d4e973fda7210ad3f9d87886eead8f03cb306410ac574a48faf8eaead573537",
        "verification.json":"5e03f2da0800ef0ae9ffccd792deb0231ba1d31ea44f34d29da448920a121738"}
MODES = ("legacy","selective","conflict","layered","visible_plus","inspect_all")


def route(snapshot,mode):
    require(mode in MODES,"invalid comparison")
    if mode not in ("layered","visible_plus"):
        return mode
    mm = position(snapshot)  # validate the submitted evidence before routing
    if mm is None:
        return "legacy"
    layer = json.loads(snapshot)["finding"]
    if layer=="send" or mode=="visible_plus" and layer=="target":
        return "conflict"
    return "selective"


def summarize(rows):
    result = {}
    for r in rows:
        v = r["metrics"]
        opened = r["mm"] is not None
        lost = opened and not r["original"]["stable"]
        scopes = ["all",r["stratum"]]
        if opened:
            scopes += ["opened","opened_"+r["stratum"],"lost" if lost else "stable"]
        for scope in scopes:
            table = result.setdefault(scope,{}).setdefault(str(r["phase"]),{})
            for m,t in v.items():
                ok = t["controlled"]
                table.setdefault(m,Counter()).update(
                    n=1,controlled=int(ok),trials=len(t["steps"]),reads=t["reads"],
                    review=int(r["records"][m]["path"]=="review"),
                    gained=int(ok and not v["selective"]["controlled"]),
                    lost=int(not ok and v["selective"]["controlled"]),
                    behind=int(not ok and v["inspect_all"]["controlled"]),
                    ahead=int(ok and not v["inspect_all"]["controlled"]),
                    regression=int(not ok and r["original"]["controlled"]),
                    stable=int(t["stable"]),success=int(t["success"]))
    return result


def verdict(metrics,expected):
    reasons = []
    for p in ("0","38"):
        group = metrics["all"][p]
        x,y = group["layered"],group["inspect_all"]
        if x["n"]!=expected or x["behind"] or x["regression"] or x["lost"]:
            reasons.append("coverage_or_quality_"+p)
        if x["trials"]>=y["trials"] or x["reads"]>=y["reads"]:
            reasons.append("no_joint_saving_"+p)
    return dict(passed=not reasons,reasons=reasons,active="legacy")


def develop(out):
    require(all(sha(PREV/k)==h for k,h in PINS.items()),"archive drift")
    out.mkdir(parents=True,exist_ok=False)
    d=json.loads((PREV/"design.json").read_bytes())
    cut=d["model"]["threshold"]
    write(out/"design.json",dict(code=sha(Path(__file__)),source=PINS,threshold=cut,
        rule="opened send -> conflict, otherwise selective; non-opened -> legacy",
        comparator="visible_plus routes visible target conflicts to conflict as well",
        advance="Recover 32 vs selective without a paired loss. Match or beat inspect_all quality "
                "and save both trials and reads at each phase. Historical reuse only."))
    rows=[]
    with (out/"cases.jsonl").open("x") as stream:
        for r in map(json.loads,(PREV/"cases.jsonl").read_bytes().splitlines()):
            q=encode(r["input"])
            paths={m:route(q,m) for m in MODES}
            # Only one previously executed path is read per arm after selection.
            rec={m:r["records"][a] for m,a in paths.items()}
            vals={m:r["metrics"][a] for m,a in paths.items()}
            for m,a in paths.items():
                req=plan(q,cut,a)
                require(vals[m]["steps"][0]==req["first"] and req["review"]==(rec[m]["path"]=="review"),
                        "archive mismatch")
                if req["review"]:
                    require(follow(q,cut,a,encode(rec[m]["receipt"]))==rec[m]["action"],"second mismatch")
            row=dict(r,records=rec,metrics=vals,paths=paths,stratum="historical")
            rows.append(row)
            stream.write(encode(row)+"\n")
    metrics=summarize(rows)
    result=verdict(metrics,384)
    result["passed"] &= all(metrics["all"][p]["layered"]["gained"]==32 for p in ("0","38"))
    write(out/"verification.json",dict(design=sha(out/"design.json"),cases=sha(out/"cases.jsonl"),
          metrics=metrics,decision=result))
    for p,t in metrics["opened"].items():
        print(p,{m:(v["controlled"],v["trials"],v["reads"]) for m,v in t.items()})
    print(result,sha(out/"verification.json"))


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    develop(p.parse_args().out)
