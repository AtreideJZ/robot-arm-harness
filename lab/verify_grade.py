"""Replay committed choices and audit changes at command, target and physical levels."""
import argparse
from collections import Counter
from math import dist
import json
from pathlib import Path

from blind_data import archive, encode, require, sha, write
from verify_plant import ARMS, as_delay, schedule
from verify_trials import locked, submit
from verify_agent import conclude


def score(t):
    events=t["events"]
    trace=t["trace"]
    lower=t["ticks"][:120]
    touch=next((row[0] for row in lower if row[2]),None)
    end=len(events)
    stable=len(lower)==120 and all(x[1]==2 for x in lower[-5:])
    aligned=end>=66 and dist(trace[66]["block"],trace[66]["goal"])<=.025
    release=(end>=69 and all(e["stage"]=="release" and e["sent"][3]==1 and
             all(x==e["driver"] for x in e["applied"]) for e in events[66:69])
             and all(x[1]==0 for x in t["ticks"][175:180]) and bool(trace[69]["table"]))
    return dict(stopped=t["end"]=="gate_blocked",steps=end,success=t["success"],touch=touch,
                released=release,stable=stable,aligned=aligned,
                controlled=bool(t["success"] and stable and aligned and release and not touch),
                command_restored=[e["step"] for e in events if e["restored"]],
                target_restored=[[e["step"],r["ms"]] for e in events for r in e["reads"] if r["restored"]],
                observed_mismatch=[[e["step"],r["ms"]] for e in events for r in e["reads"]
                                   if r["observed"]!=e["driver"]],
                wrong_ticks=sum(x!=e["driver"] for e in events for x in e["applied"]))


def same_motion(a,b):
    return all(a[k]==b[k] for k in ("trace","ticks","checks","decisions","order","success","end","alarm"))


def audit_arm(t,base,f,mode):
    """A reported correction alone cannot pass; verify the signal that reached integration."""
    events=t["events"]
    start=f.get("step")
    end=len(events)
    require(end+1==len(t["trace"])==len(t["checks"]) and
            len(t["ticks"])==20*(min(end,69)-60), "incomplete run")
    if start:
        require(end>=start and t["trace"][:start]==base["trace"][:start]
                and t["ticks"][:20*(start-61)]==base["ticks"][:20*(start-61)],"prefix drift")
        src=events[start-1]
        orig=base["events"][start-1]
        require(src["expected"]==orig["expected"] and src["presented"]==orig["presented"],
                "different input")
        if "at" in f:
            j=f["at"]//2
            require(src["applied"][:j]==orig["applied"][:j] and
                    t["ticks"][:20*(start-61)+j]==base["ticks"][:20*(start-61)+j],"pulse prefix")
    for i,e in enumerate(events,1):
        trigger=i==start
        changed=trigger and "before" in f
        restored=changed and mode=="send"
        require(t["checks"][i-1]["gate"]["allow"] and t["checks"][i-1]["executed_step"]==i
                and i==e["step"] and e["sent"]==t["trace"][i]["action"],"action alignment")
        require((e["presented"]!=e["expected"])==changed and e["restored"]==restored
                and e["sent"]==(e["expected"] if restored else e["presented"]),"unexpected send")
        if changed:
            require(abs(e["presented"][3]-f["before"])<1e-7,"wrong buffer")
        driver=[q+e["sent"][3] for q in t["trace"][i-1]["observation"][9:11][::-1]]
        require(driver==e["driver"],"wrong reference")
        if not 61<=i<=69:
            require(not e["applied"] and not e["reads"],"out-of-window read")
            continue
        times=schedule(mode)
        require([r["ms"] for r in e["reads"]]==list(times) and len(e["applied"])==20,
                "schedule drift")
        at=f.get("at") if trigger else None
        wrong=at==0
        for j,actual in enumerate(e["applied"]):
            ms=2*j
            if ms in times:
                r=e["reads"][times.index(ms)]
                require((r["observed"]!=driver)==wrong and
                        r["restored"]==(wrong and mode in ("target","fast")), "read or restore error")
                if wrong:
                    require(r["observed"]==base["events"][i-1]["applied"][at//2],"injection changed")
                if r["restored"]:
                    wrong=False
            if ms and ms==at:
                wrong=True
            require(actual==(base["events"][i-1]["applied"][at//2] if wrong else driver),
                    "unexpected applied target")
            tick=t["ticks"][(i-61)*20+j]
            require(tick[0]==(i-61)*20+j+1 and tick[3]==(f.get("friction",1) if trigger else 1),
                    "surface drift")
    result=score(t)
    if not (result["command_restored"] or result["target_restored"]):
        require(same_motion(t,base), "uncontrolled physical difference")
    return result


def check(treatments,original,f):
    require(set(treatments)==set(ARMS),"missing arm")
    base=treatments["none"]
    require(as_delay(base)==original,"3.6.2 reproduction failed")
    return {m:audit_arm(treatments[m],base,f,m) for m in ARMS}


def count(records):
    return dict(n=len(records), **{k:sum(bool(r[k]) for r in records) for k in (
        "stopped","touch","released","success","controlled","command_restored","target_restored")})


def summarize(rows,phase):
    def choice(r):
        return r["choices"][str(phase)]
    def chosen(r):
        return r["arms"][choice(r)["action"]]
    def comparison(group):
        return {**{m:count([r["arms"][m] for r in group]) for m in ARMS},
                "chosen":count([chosen(r) for r in group])}
    stops=[r for r in rows if r["arms"]["none"]["stopped"]]
    quiet=[r for r in rows if not r["arms"]["none"]["stopped"]]
    visible=[r for r in quiet if choice(r)["reason"]=="quiet_conflict"]
    diagnosed=[r for r in stops if choice(r)["action"] in ("send","target")]
    wrong=[r["arms"]["target" if choice(r)["action"]=="send" else "send"] for r in diagnosed]
    return dict(choices=Counter(choice(r)["action"] for r in rows),
        conclusions=Counter(choice(r)["conclusion"] for r in rows),
        overall=comparison(rows),stops=comparison(stops),quiet_conflicts=comparison(visible),
        by_choice={m:comparison([r for r in rows if choice(r)["action"]==m])
                   for m in ("send","target","none","dense")},
        wrong_component=count(wrong),
        same_step_supported=sum(choice(r)["conclusion"]=="supported_here" and
                                r["trigger"]==r["arms"]["none"]["steps"] for r in stops),
        delayed_supported=sum(choice(r)["conclusion"]=="supported_here" and
                              r["trigger"]!=r["arms"]["none"]["steps"] for r in stops),
        regressions=sum(r["arms"]["none"]["controlled"] and not chosen(r)["controlled"] for r in rows),
        timing_gain=sum(r["arms"]["fast"]["controlled"] and not r["arms"]["target"]["controlled"]
                        for r in stops if choice(r)["action"]=="target"),
        timing_loss=sum(not r["arms"]["fast"]["controlled"] and r["arms"]["target"]["controlled"]
                        for r in stops if choice(r)["action"]=="target"))


def grade(plan,runs,out):
    d,lock,orig=locked(plan)
    receipt=json.loads((runs/"receipt.json").read_bytes())
    require(sha(plan/"lock.json")==receipt["lock"] and sha(runs/"raw.jsonl.gz")==receipt["raw"],
            "mismatched runs")
    submitted=list(map(json.loads,(plan/"proposals.jsonl").read_bytes().splitlines()))
    entries={(r["seed"],r["name"],r["phase"]):r for r in submitted}
    require(len(entries)==len(submitted)==lock["submissions"],"incomplete selection")
    rows=[]
    for l,stored,b in zip(d["layouts"],archive(orig),archive(runs/"raw.jsonl.gz"),strict=True):
        seed=l["seed"]
        require(l==stored["layout"]==b["layout"],"layout mismatch")
        require(set(b["runs"])=={k for k in d["fixtures"] if [seed,k] not in lock["skipped"]},"omission")
        for name,trials in b["runs"].items():
            f=d["fixtures"][name]
            original=stored["runs"][name]
            arms=check(trials,original,f)
            choices={}
            for p in d["phases"]:
                r=entries.pop((seed,name,p))
                verified=submit(original,f,p,r["history"])
                require(all(verified[k]==r[k] for k in verified),"edited proposal")
                action=r["proposal"]["action"]
                require(action in ("none","send","target","dense"),"outside budget")
                chosen=arms[action]
                result=conclude(action,arms["none"],chosen)
                if action in ("send","target"):
                    other="target" if action=="send" else "send"
                    require(same_motion(trials[other],trials["none"]),"wrong channel had effect")
                choices[str(p)]=dict(**r["proposal"],conclusion=result,finding=r["input"]["finding"],
                    at_step=r["input"]["at_step"])
            rows.append(dict(seed=seed,name=name,trigger=f.get("step"),at_ms=f.get("at"),arms=arms,choices=choices))
    require(not entries and len(rows)*len(ARMS)==receipt["branches"],"missing trial")
    out.mkdir(parents=True,exist_ok=False)
    path=out/"cases.jsonl"
    with path.open("x") as stream:
        for r in rows:
            stream.write(encode(r)+"\n")
    report=dict(layouts=len(d["layouts"]),fresh=d["fresh"],branches=receipt["branches"],
                matched=len(rows),unexposed=lock["skipped"],cases=sha(path),
                receipt=sha(runs/"receipt.json"),grader=sha(Path(__file__)),
                phases={str(p):summarize(rows,p) for p in d["phases"]})
    write(out/"verification.json",report)
    for p,v in report["phases"].items():
        print(p,v["choices"],v["conclusions"],v["stops"]["chosen"],v["timing_gain"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("plan","runs","out"):
        parser.add_argument("--"+arg,type=Path,required=True)
    grade(**vars(parser.parse_args()))
