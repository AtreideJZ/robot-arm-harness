"""3.5.4. Freeze fresh layouts, run shadow first, replay all comparisons."""
from concurrent.futures import ProcessPoolExecutor
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym

import arm
from audit_online import read, records
from audit_routes import digest
from command_guard import expected_grip
from readback_sim import FIXTURES, MODES, READS, assess, run
from demo import HERE, write_json, write_jsonl
from experience_data import A,B,online
from harness.experience import identifier
from holdout_routes import endpoint
from command_trials import contract as earlier_contract, frozen as old_layouts, old_starts as prior
from lower_trials import COUNTS
from route_versions import seal, verified


OLD = HERE/"results/phase3-5-3-v2-design"
FIRST,LIMIT = 3400000,3900000


def contract():
    earlier=earlier_contract()
    return dict(version="actuator-target-v1",previous=digest(OLD/"protocol.json"),
        runtime=earlier["runtime"],sources={**earlier["sources"],**{k:digest(HERE/k)
            for k in ("readback_sim.py","readback_trials.py")}},
        seeds=[FIRST,LIMIT],counts=COUNTS,geometry=earlier["geometry"],
        task="place",planner=earlier["planner"],max_steps=80,
        tick_ms=2,control_ms=40,monitor_ms=10,fixtures=FIXTURES,modes=list(MODES),
        contract="Keep original active Gate and enforce 3.5.3 before sending. Compare absolute "
                 "joint targets from pre-write position + sent value with ctrl. No deployment.",
        timing="0 ms fault precedes first read. Positive times follow any scheduled read at that "
               "time. Poll only during steps 61-69, otherwise one check at write. No added latency.",
        reads_ms=READS,shadow="Only log at 0 ms. Require clean baseline equality before correction.",
        primary="Step 66 early overwrite: shadow versus once. Separate tests at +2 and +4 ms. "
                "Report exposed only and all task successes, detection, wrong ticks, early touch "
                "and controlled placement. No extrapolation after Gate stops.",
        controlled=earlier["controlled"]+" Also require correct actuator targets during release.",
        loss=earlier["loss"])


def old_starts():
    seen=prior()
    seen.update(x["start_id"] for x in old_layouts(OLD))
    if len(seen)!=588:
        raise ValueError("Incomplete prior split")
    return seen


# Same reset geometry as the locked 3.5.3 sampler, separate seed range.
def sample(exclude):
    seen,counts,layouts=set(exclude),Counter(),[]
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(FIRST,LIMIT):
            obs,_=env.reset(seed=seed)
            s,g=obs["achieved_goal"],obs["desired_goal"]
            start=s[:2].tolist()
            sid=identifier(start)
            if abs(g[2]-s[2])>.001 or sid in seen:
                continue
            group,goal="natural",None
            if counts[group]>=COUNTS[group] or dist(start,g[:2])<.10:
                da,db=dist(start,A),dist(start,B)
                if max(da,db)<.27 or abs(da-db)<.04:
                    continue
                order="AB" if da>db else "BA"
                group=order+("_long" if max(da,db)>=.30 else "_adjacent")
                if counts[group]>=COUNTS[group]:
                    continue
                goal=endpoint(start,order,counts[group])
                if goal is None:
                    continue
            layouts.append(dict(seed=seed,task="place",stratum=group,start_id=sid,reset_xy=start,
                                goal_xy=goal,goal_xyz=[*(goal or g[:2].tolist()),float(g[2])]))
            seen.add(sid)
            counts[group]+=1
            if counts==COUNTS:
                return layouts
    raise ValueError("Unfilled geometry strata")


def freeze(out):
    old=old_starts()
    out.mkdir(parents=True,exist_ok=False)
    seal(out/"rules.json",dict(created=datetime.now().astimezone().isoformat(),
         contract=contract(),exclusions=identifier(sorted(old))))
    layouts=sample(old)
    seal(out/"protocol.json",dict(created=datetime.now().astimezone().isoformat(),
         rules_sha256=digest(out/"rules.json"),layouts=layouts))
    print("Frozen",len(layouts),"new starts",layouts[0]["seed"],layouts[-1]["seed"])


def frozen(folder):
    rules,batch=verified(folder/"rules.json"),verified(folder/"protocol.json")
    old=old_starts()
    layouts=batch["layouts"]
    ids={x["start_id"] for x in layouts}
    if (rules["contract"]!=contract() or rules["exclusions"]!=identifier(sorted(old))
            or batch["rules_sha256"]!=digest(folder/"rules.json") or ids&old
            or len(ids)!=len(layouts) or len({x["seed"] for x in layouts})!=len(layouts)
            or Counter(x["stratum"] for x in layouts)!=COUNTS
            or any(not FIRST<=x["seed"]<LIMIT or x["start_id"]!=identifier(x["reset_xy"])
                   for x in layouts)):
        raise ValueError("Changed inputs or reused starts")
    return layouts


def validate(t,name,mode):
    tr,events,checks=t["trace"],t["events"],t["checks"]
    if len(tr)!=len(events)+1 or len(checks)!=len(tr):
        raise ValueError("Incomplete execution")
    if any(len(v)!=20*max(0,min(69,len(events))-60) for v in t["ticks"].values()):
        raise ValueError("Missing physical ticks")
    if t["end"]=="gate_blocked" and (checks[-1]["gate"]["allow"] or checks[-1]["executed_step"] is not None):
        raise ValueError("Invalid stop")
    f=FIXTURES[name]
    for step,e in enumerate(events,1):
        row=tr[step]
        gate=checks[step-1]
        intent=gate["intent"]
        if (not gate["gate"]["allow"] or gate["executed_step"]!=step or row["step"]!=step
                or intent["based_on_step"]!=step-1 or e["step"]!=step or e["stage"]!=row["stage"]
                or e["target_id"]!=row.get("target_id")
                or any(e[k]!=intent[k] for k in ("stage","attempt_id","plan_version"))):
            raise ValueError("Stale command")
        cmd=e["sent"]
        if (cmd!=row["action"] or cmd!=e["expected"] or cmd!=e["presented"] or e["mismatch"]
                or e["restored"] or cmd[3]!=expected_grip(e["stage"])):
            raise ValueError("Upstream change")
        q=tr[step-1]["observation"][9:11][::-1]
        ref=[v+cmd[3] for v in q]
        window=61<=step<=69
        times=READS[mode] if window else [0]
        if (ref!=e["driver"] or [r["ms"] for r in e["reads"]]!=times
                or len(e["applied"])!=(20 if window else 1) or e["latched"]!=e["applied"][0]):
            raise ValueError("Missing or stale actuator record")
        fault=f if step==f.get("step") else {}
        current=ref
        reads=iter(e["reads"])
        for i,actual in enumerate(e["applied"]):
            ms=2*i
            if ms==fault.get("at_ms"):
                # The late write uses live qpos. The logged sum of both joints is independent.
                width=sum(q) if not ms else t["ticks"]["width"][(step-61)*20+i-1]
                if ms:
                    if abs(sum(actual)-2*fault["value"]-width)>1e-12:
                        raise ValueError("Wrong late write")
                else:
                    current=[v+fault["value"] for v in q]
            if ms in times:
                diff=current!=ref
                restore=diff and mode!="shadow"
                if next(reads)!=dict(ms=ms,observed=current,mismatch=diff,restored=restore):
                    raise ValueError("Readback evidence mismatch")
                if restore:
                    current=ref
            if ms and ms==fault.get("at_ms"):
                current=actual
            if current!=actual:
                raise ValueError("Bad applied target")
        if window:
            for k in ("fingers","table"):
                if t["ticks"][k][20*(step-60)-1]!=row[k]:
                    raise ValueError("Unmatched contact")
    return assess(t,name)


def simulate(job):
    x,modes=job
    record=dict(layout=x,runs={})
    if "shadow" in modes:
        normal=online(x)
        record["baseline"]=dict(trace=normal["trace"],checks=normal["checks"],
                                success=normal["result"]["success"])
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env:
        for m in modes:
            record["runs"][m]={k:run(env,x,k,m) for k in FIXTURES}
    return record


def verify(record):
    x,runs=record["layout"],record["runs"]
    clean=runs["shadow"]["clean"]
    if any(clean[k]!=record["baseline"][k] for k in ("trace","checks","success")):
        raise ValueError("Original scheduler changed")
    rows=[]
    for name,f in FIXTURES.items():
        row=dict(seed=x["seed"],stratum=x["stratum"],fixture=name)
        shadow=runs["shadow"][name]
        for m,g in runs.items():
            t=g[name]
            score=row[m]=validate(t,name,m)
            if t["trace"][0]["block"][:2]!=x["reset_xy"]:
                raise ValueError("Changed start")
            step=f.get("step",1)
            if t["trace"][:step]!=clean["trace"][:step]:
                raise ValueError("Different history before fault")
            if score["reached"] and t["events"][step-1]["driver"]!=clean["events"][step-1]["driver"]:
                raise ValueError("Unpaired driver")
            if "value" not in f or not score["reached"] or m in ("shadow","once") and f["at_ms"]:
                reference=shadow
            elif not score["wrong_ticks"]:
                reference=clean
            else:
                reference=None
            if reference and any(t[k]!=reference[k] for k in ("trace","checks","ticks","success","alarm","decisions")):
                raise ValueError("Changed unmodified branch")
            if score["reached"] and f.get("at_ms",0)>0:
                i=f["at_ms"]//2
                prefix=(step-61)*20+i
                if (any(t["ticks"][k][:prefix]!=clean["ticks"][k][:prefix] for k in t["ticks"])
                        or t["events"][step-1]["applied"][i]!=shadow["events"][step-1]["applied"][i]):
                    raise ValueError("Unmatched late write")
        rows.append(row)
    return rows


def pilot(out):
    s=next(records(HERE/"results/phase3-5-3-v2-enforce/raw.jsonl.gz"))
    x=s["layout"]
    if x["seed"]!=2900000:
        raise ValueError("Pilot source changed")
    record=simulate((x,MODES))
    rows=verify(record)
    for name,old in (("clean","clean"),("early","after_open"),("slide","slide"),("shed","shed")):
        a,b=record["runs"]["shadow"][name],s["runs"][old]
        if any(a[k]!=b[k] for k in ("trace","ticks","checks","decisions","alarm","success")):
            raise ValueError("Pilot did not reproduce 3.5.3")
    if record!=json.loads(json.dumps(record,allow_nan=False)):
        raise ValueError("Unstable JSON representation")
    out.mkdir(parents=True,exist_ok=False)
    write_json(out/"pilot.json",dict(seed=x["seed"],matched=4,rows=rows))
    print("Pilot OK",x["seed"])


def merge(left,right):
    if left["layout"]!=right["layout"] or list(left["runs"])!=["shadow"] or list(right["runs"])!=list(MODES[1:]):
        raise ValueError("Unpaired batch")
    return dict(left,runs={**left["runs"],**right["runs"]})


def checked(folder,protocol,shadow=None):
    body=verified(folder/"receipt.json")
    if (body["raw"]!=digest(folder/"raw.jsonl.gz") or body["protocol"]!=digest(protocol/"protocol.json")
            or body["shadow"]!=(digest(shadow/"receipt.json") if shadow else None)
            or body["layouts"]!=sum(COUNTS.values()) or body["normal_release"]<=0
            or body["modes"]!=(list(MODES[1:]) if shadow else ["shadow"])):
        raise ValueError("Incomplete or stale collection")
    return body


def collect(protocol,out,shadow,workers):
    layouts=frozen(protocol)
    modes=MODES[1:] if shadow else MODES[:1]
    if shadow:
        checked(shadow,protocol)
    out.mkdir(parents=True,exist_ok=False)
    raw=out/"raw.jsonl.gz"
    prior=records(shadow/"raw.jsonl.gz") if shadow else [None]*len(layouts)
    normal=release=0
    with ProcessPoolExecutor(workers) as pool,gzip.open(raw,"xt",encoding="utf8",compresslevel=1) as stream:
        for i,(record,prev) in enumerate(zip(pool.map(simulate,((x,modes) for x in layouts)),prior,strict=True),1):
            verify(merge(prev,record) if shadow else record)
            clean=record["runs"][modes[0]]["clean"]["events"]
            normal+=len(clean)
            release+=sum(e["stage"]=="release" for e in clean)
            stream.write(json.dumps(record,allow_nan=False,separators=(",",":"))+"\n")
            if i%8==0:
                print(modes,i,flush=True)
    seal(out/"receipt.json",dict(protocol=digest(protocol/"protocol.json"),layouts=len(layouts),
        modes=list(modes),raw=digest(raw),normal=normal,normal_release=release,
        shadow=digest(shadow/"receipt.json") if shadow else None,
        completed=datetime.now().astimezone().isoformat()))


def summarize(rows):
    exposed=[r for r in rows if r["shadow"]["reached"]]
    result=dict(total=len(rows),exposed=len(exposed),skipped=len(rows)-len(exposed))
    for m in MODES:
        values=[r[m] for r in exposed]
        result[m]={k:sum(bool(v[k]) for v in values) for k in (
            "alerts","restored_target","wrong_ticks","touch","dual_at_table","loss","stable",
            "released","success","controlled","monitor_tick")}
        result[m].update(all_success=sum(r[m]["success"] for r in rows),
            gate_blocked=sum(v["end"]=="gate_blocked" for v in values),
            prevented=sum(bool(r["shadow"]["touch"]) and r[m]["controlled"] for r in exposed),
            new_touch=sum(not r["shadow"]["touch"] and bool(r[m]["touch"]) for r in exposed),
            regressed=sum(r["shadow"]["success"] and not r[m]["success"] for r in exposed))
    return result


def grade(protocol,shadow,active,out,replay,workers):
    layouts=frozen(protocol)
    receipts=[checked(shadow,protocol),checked(active,protocol,shadow)]
    rows=[]
    with ProcessPoolExecutor(workers) as pool:
        reruns=pool.map(simulate,((x,MODES) for x in layouts)) if replay else [None]*len(layouts)
        pairs=zip(layouts,records(shadow/"raw.jsonl.gz"),records(active/"raw.jsonl.gz"),reruns,strict=True)
        for i,(x,a,b,other) in enumerate(pairs,1):
            record=merge(a,b)
            if record["layout"]!=x or replay and record!=other:
                raise ValueError("Physical replay or layout mismatch")
            rows.extend(verify(record))
            if i%8==0:
                print("Verified",i,flush=True)
    summary={n:summarize([r for r in rows if r["fixture"]==n]) for n in FIXTURES}
    out.mkdir(parents=True,exist_ok=False)
    write_jsonl(out/"cases.jsonl",rows)
    write_json(out/"verification.json",dict(receipts=receipts,physical_replay=replay,comparisons=len(rows),
        branches=len(rows)*len(MODES),by_fixture=summary,cases_sha256=digest(out/"cases.jsonl")))
    print("Early",summary["early"]["once"],"late4",summary["late4"]["poll2"])


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    choice=cli.add_mutually_exclusive_group(required=True)
    for flag in ("pilot","freeze","collect","grade"):
        choice.add_argument("--"+flag,action="store_true")
    for key in ("protocol","shadow","active","out"):
        cli.add_argument("--"+key,type=Path,required=key=="out")
    cli.add_argument("--replay",action="store_true")
    cli.add_argument("--workers",type=int,default=4)
    a=cli.parse_args()
    if a.pilot:
        pilot(a.out)
    elif a.freeze:
        freeze(a.out)
    elif a.collect and a.protocol and not a.active:
        collect(a.protocol,a.out,a.shadow,a.workers)
    elif a.grade and a.protocol and a.shadow and a.active:
        grade(a.protocol,a.shadow,a.active,a.out,a.replay,a.workers)
    else:
        cli.error("Use --protocol for collection; add --shadow for enforcement; grade both folders.")
