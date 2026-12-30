"""Paired CPU experiments for 3.6.7. Separate the policy receipt from offline grading."""
import argparse
from collections import Counter
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import arm
from blind_data import HERE, RESULTS, archive, encode, require, sha, write
from harness.experience import fingerprint, identifier
from memory_trials import sources, wave
from release_probe import MODES, calibrate, follow, plan, position
from second_agent import choose, feedback
from second_trials import baseline_rows, measure, plan_actions, seal
from verify_grade import audit_arm

OLD = RESULTS/"phase3-6-6-check"
PINS = {"design.json":"f2155b6aa52cba593e9b9aa30979b69baa7dd7dc4b87780e8cfb5d78d3412471",
        "cases.jsonl":"801d653ba42ae7676b55a1293915337811dd9467a1473e614c4ca80d8ee01557",
        "wave0.jsonl.gz":"fd0d5b01d92c8b16051c255361925d8754f618a9ef7f5fae1b83d8c873dea600"}


def model():
    require(all(sha(OLD/k)==h for k,h in PINS.items()),"old evidence changed")
    views = {}
    for r in map(json.loads,(OLD/"cases.jsonl").read_bytes().splitlines()):
        mm = position(encode(r["input"]))
        if mm is not None:
            views.setdefault((r["seed"],r["name"]),{})[r["phase"]] = (mm,not r["original"]["stable"])
    require(len(views)==85 and all(v[0]==v[38] for v in views.values()),"unmatched views")
    return calibrate([v[38] for v in views.values()])


def layouts(excluded):
    chosen,used = [],set(excluded)
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(7100000,7150000):
            obs,_ = env.reset(seed=seed)
            start,goal = obs["achieved_goal"],obs["desired_goal"]
            xy = start[:2].tolist()
            key = identifier(xy)
            if key in used or abs(start[2]-goal[2])>.001 or dist(xy,goal[:2])<.10:
                continue
            used.add(key)
            chosen.append(dict(seed=seed,reset_xy=xy,start_id=key,goal_xy=None,goal_xyz=goal.tolist()))
            if len(chosen)==16:
                return chosen
    raise ValueError("insufficient new layouts")


def design(dev):
    m = model()
    old = json.loads((OLD/"design.json").read_bytes())
    used = set(old["excluded"]) | {l["start_id"] for l in old["layouts"]}
    require(len(used)==724 and fingerprint()==old["runtime"],"runtime or history mismatch")
    fixtures = {k:old["fixtures"][k] for k in ("clean","s61t34","s61t36","soft64",
                 "s66t30","s66t32","s66t34","s66t36")}
    if not dev:
        fixtures.update(slide=old["fixtures"]["slide"],s66t26=dict(step=66,at=26),
                        s66t28=dict(step=66,at=28),s66t38=dict(step=66,at=38),
                        s65t34=dict(step=65,at=34),s65t36=dict(step=65,at=36))
        for k in (2,4,6,8,10,12,15,20,30,50):
            fixtures["buffer"+str(k)] = dict(step=66,before=k/1000)
    return dict(sources=sources(),local={k:sha(HERE/k) for k in ("release_probe.py","release_trials.py")},
                prior=PINS,runtime=fingerprint(),model=m,development=dev,fixtures=fixtures,
                layouts=old["layouts"] if dev else layouts(used),excluded=sorted(used),
                phases=[0,38],modes=MODES,max_verifications=2,
                primary="opened diagnoses only: predict absence of continuous two-finger contact in last "
                        "10 ms. Count TP/FP/FN/TN and paired controlled gains/losses vs legacy. "
                        "Grade complete batch separately. Final trial only; no pooling phases.",
                policy="Use same pre-release mean twice. If flagged and not localized, inspect densely "
                       "before correcting. At most two trials. Legacy touch and stop behavior retained "
                       "outside reviewed branches. Truth and grade never fed into new review.",
                decision="Research only. No default changes. Check new buffer and timing conditions "
                         "separately from repeated fixtures. Report any miss or regression.")


def prepare(rows,d):
    threshold = d["model"]["threshold"]
    for r in rows:
        q = encode(r["input"])
        r["mm"] = position(q)
        r["requests"] = {m:plan(q,threshold,m) for m in MODES}
        r["first"] = {m:v["first"] for m,v in r["requests"].items()}


def review(r,trial,threshold):
    records = {}
    for m,a in r["first"].items():
        t = trial[a]
        if r["requests"][m]["review"]:
            require(t["trace"][67]["stage"]=="release","review did not reach release")
            receipt = dict(mm=sum(t["trace"][66]["observation"][9:11])*500,
                           mismatch=any(v["observed"]!=e["driver"] for e in t["events"][:66] for v in e["reads"]))
            b = follow(encode(r["input"]),threshold,m,encode(receipt))
            records[m] = dict(receipt=receipt,action=b,path="review")
        else:
            # Preserve the old adjudicator for gate stops and early table touch.
            s = feedback(r["input"],a,measure(t))
            decision = choose("adaptive",s)
            records[m] = dict(action=decision["action"],path="legacy",reason=decision["reason"])
    return dict(**r,records=records,second={m:v["action"] for m,v in records.items()})


def grade(r,base,first,second):
    metrics = {}
    for m,a in r["first"].items():
        b = r["second"][m]
        u = measure(first[a])
        last = second[b] if b else first[a]
        v = measure(last)
        metrics[m] = dict(steps=[a]+([b] if b else []),reads=u["reads"]+(v["reads"] if b else 0),
                          success=v["success"],stable=v["stable"],controlled=v["controlled"],
                          touch=v["touch"],restored=v["target_restored"] or v["command_restored"],
                          contacts=[t[1] for t in last["ticks"][115:120]])
    return dict(seed=r["seed"],name=r["name"],phase=r["phase"],input=r["input"],mm=r["mm"],
                records=r["records"],original=measure(base),contacts=[t[1] for t in base["ticks"][115:120]],
                metrics=metrics)


def evaluate(rows,d,out,n):
    groups = {l["seed"]:[] for l in d["layouts"]}
    for r in rows:
        groups[r["seed"]].append(r)
    logs = [archive(out/f"wave{i}.jsonl.gz") for i in range(n+1)]
    if d["development"]:
        logs.append(archive(OLD/"wave0.jsonl.gz"))
    for seed,blocks in zip(groups,zip(*logs,strict=True),strict=True):
        require(all(b["seed"]==seed for b in blocks),"layout mismatch")
        checked = set()
        for r in groups[seed]:
            k = r["name"]
            base = blocks[0]["runs"][k]["none"]
            first = blocks[1]["runs"][k]
            second = blocks[2]["runs"].get(k,{}) if n==2 else {}
            if k not in checked:
                if d["development"]:
                    require(base==blocks[-1]["runs"][k]["none"],"old case drift")
                for a,t in (second if n==2 else first).items():
                    audit_arm(t,base,d["fixtures"][k],a)
                checked.add(k)
            yield review(r,first,d["model"]["threshold"]) if n==1 else grade(r,base,first,second)


def summarize(rows,d):
    result = {}
    for r in rows:
        scope = "buffer" if r["name"].startswith("buffer") else (
            "repeat" if r["name"] in list(d["fixtures"])[:8] else "other")
        opened = r["mm"] is not None
        lost = opened and not r["original"]["stable"]
        alert = opened and r["mm"]>=d["model"]["threshold"]
        for label in ["all",scope]+(["opened"] if opened else [])+(["lost"] if lost else []):
            t = result.setdefault(label,{}).setdefault(str(r["phase"]),dict(detector=Counter(),arms={}))
            if opened:
                t["detector"][("tp" if alert else "fn") if lost else ("fp" if alert else "tn")]+=1
            old = r["metrics"]["legacy"]["controlled"]
            for m,v in r["metrics"].items():
                t["arms"].setdefault(m,Counter()).update(
                    n=1,success=int(v["success"]),controlled=int(v["controlled"]),stable=int(v["stable"]),
                    gains=int(v["controlled"] and not old),losses=int(old and not v["controlled"]),
                    trials=len(v["steps"]),reads=v["reads"],follow=int(len(v["steps"])==2),
                    reviewed=int(r["records"][m]["path"]=="review"))
    return result


def experiment(out,dev):
    out.mkdir(parents=True,exist_ok=False)
    d = design(dev)
    h = seal(out/"design.json",d)
    zero = {str(l["seed"]):{k:["none"] for k in d["fixtures"]} for l in d["layouts"]}
    h = wave(out,d,0,zero,h)
    rows,skipped = baseline_rows(d,out)
    prepare(rows,d)
    h = seal(out/"first.json",dict(previous=h,rows=rows,skipped=skipped))
    h = wave(out,d,1,plan_actions(d,rows,"first"),h)
    rows = list(evaluate(rows,d,out,1))
    h = seal(out/"second.json",dict(previous=h,rows=rows))
    h = wave(out,d,2,plan_actions(d,rows,"second"),h)
    rows = list(evaluate(rows,d,out,2))
    with (out/"cases.jsonl").open("x") as stream:
        for r in rows:
            stream.write(encode(r)+"\n")
    require(all(sha(HERE/k)==v for k,v in d["local"].items()) and model()==d["model"],"drift")
    s = summarize(rows,d)
    write(out/"verification.json",dict(design=sha(out/"design.json"),previous=h,cases=sha(out/"cases.jsonl"),
        skipped=skipped,metrics=s,active="legacy"))
    print("Opened",s["opened"]["38"]["detector"],"Skipped",len(skipped),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--development",action="store_true")
    args=parser.parse_args()
    experiment(args.out,args.development)
