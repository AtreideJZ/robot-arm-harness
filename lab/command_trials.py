"""3.5.3. Freeze, validate shadow mode first, then run the isolated restoring adapter."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import numpy as np

import arm
from audit_online import read, records
from audit_routes import digest
from command_guard import expected_grip
from command_sim import FIXTURES, MODES, assess, run
from demo import HERE, write_json, write_jsonl
from experience_data import A,B,online
from harness.experience import identifier
from holdout_routes import endpoint
from interrupt_trials import contract as earlier_contract, frozen as old_layouts, old_starts as prior
from lower_trials import COUNTS
from route_versions import seal, verified

OLD = HERE/"results/phase3-5-2-design"
FIRST,LIMIT = 2900000,3400000


def contract():
    earlier=earlier_contract()
    return dict(version="command-guard-v1",previous=digest(OLD/"protocol.json"),
        runtime=earlier["runtime"],sources={**earlier["sources"],**{k:digest(HERE/k)
            for k in ("command_guard.py","command_sim.py","command_trials.py")}},
        seeds=[FIRST,LIMIT],counts=COUNTS,geometry=earlier["geometry"],
        task="place",planner=earlier["planner"],max_steps=80,
        tick_ms=2,control_ms=40,monitor_ms=10,fixtures=FIXTURES,modes=list(MODES),
        contract="Existing Gate admits a stage. Seal the skill vector in float32 only after stage approval. "
                 "Only valid gripper mismatch can be corrected. Keep the original Gate active.",
        shadow="Run all shadow cases first. Require exact original nominal traces and checks, "
               "and no false alerts on clean commands including planned release before enforcement.",
        primary="before_open, all layouts reaching step 66. Report early touch and controlled placement "
                "paired, unexposed layouts and full counts separately.",
        controlled="No contact with table in steps 61-66. Dual fingers through last 10 ms of lower. "
                   "Aligned within 25mm at 66. All three planned release commands sent, clear of both "
                   "fingers for last 10 ms of release, on table at 69. Original task success.",
        loss="first 5 consecutive zero-finger samples during lower prior to table; no imputed ticks after stop",
        decision="No deployment. Compare physical outcomes and downstream faults separately.")


def old_starts():
    seen=prior()
    seen.update(x["start_id"] for x in old_layouts(OLD))
    if len(seen)!=524:
        raise ValueError("Incomplete prior split")
    return seen


# Same reset geometry as the locked 3.5.2 sampler, separate seed range.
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


def verify_trial(trial, name, mode):
    trace,events=trial["trace"],trial["events"]
    checks=trial["checks"]
    fixture=FIXTURES[name]
    if len(trace)!=len(events)+1 or len(checks)!=len(trace):
        raise ValueError("Incomplete execution")
    if any(len(v)!=20*max(0,min(69,len(events))-60) for v in trial["ticks"].values()):
        raise ValueError("Unrecorded physics")
    for step,(row,event,check) in enumerate(zip(trace[1:],events,checks[:-1],strict=True),1):
        intent=check["intent"]
        if (not check["gate"]["allow"] or check["executed_step"]!=step or
                row["step"]!=event["step"] or event["step"]!=step or row["stage"]!=event["stage"]
                or intent["stage"]!=row["stage"] or event["target_id"]!=row.get("target_id")
                or intent["based_on_step"]!=step-1 or event["plan_version"]!=intent["plan_version"]
                or event["attempt_id"]!=intent["attempt_id"]):
            raise ValueError("Stale execution")
        fault=fixture if fixture.get("step")==step else {}
        signed=event["expected"]
        if signed[3]!=expected_grip(row["stage"]):
            raise ValueError("Skill contract")
        buffer=[*signed[:3],float(np.float32(fault.get("before",signed[3])))]
        altered="before" in fault
        restore=altered and mode=="enforce"
        sent=signed if restore else buffer
        if (event["presented"]!=buffer or event["sent"]!=sent or row["action"]!=sent or
                event["mismatch"]!=altered or event["restored"]!=restore or
                (event["latched"]!=event["driver"])!=("actuator" in fault)):
            raise ValueError("Wrong transmission")
        if step<=69 and step>=61:
            for k in ("fingers","table"):
                if trial["ticks"][k][20*(step-60)-1]!=row[k]:
                    raise ValueError("Bad contact evidence")
    if trial["end"]=="gate_blocked" and (checks[-1]["executed_step"] is not None or
                                             checks[-1]["gate"]["allow"]):
        raise ValueError("Advanced beyond a denial")
    return assess(trial,name)


def check_group(x,group,mode,baseline=None):
    if list(group)!=list(FIXTURES):
        raise ValueError("Incomplete matrix")
    clean=group["clean"]
    if baseline is not None and (baseline["trace"]!=clean["trace"] or
            baseline["checks"]!=clean["checks"] or baseline["result"]["success"]!=clean["success"]):
        raise ValueError("Clean scheduler regression")
    results={}
    for name,trial in group.items():
        if trial["trace"][0]["block"][:2]!=x["reset_xy"]:
            raise ValueError("Changed start")
        result=verify_trial(trial,name,mode)
        step=FIXTURES[name].get("step")
        if step:
            if (trial["trace"][:step]!=clean["trace"][:step] or
                    trial["events"][:step-1]!=clean["events"][:step-1]):
                raise ValueError("Unpaired prefix")
            if result["reached"]:
                if trial["events"][step-1]["expected"]!=clean["events"][step-1]["expected"]:
                    raise ValueError("Different skill command")
            elif trial!=clean:
                raise ValueError("Unreached fixture changed behavior")
        if mode=="enforce" and "before" in FIXTURES[name]:
            for k in ("trace","checks","decisions","ticks","alarm","end","order","success"):
                if trial[k]!=clean[k]:
                    raise ValueError("Restoration did not reproduce nominal motion")
        results[name]=result
    if mode=="shadow":
        a,b=group["before_open"],group["after_open"]
        if (a["ticks"]!=b["ticks"] or a["checks"]!=b["checks"] or
                [r["observation"] for r in a["trace"]]!=[r["observation"] for r in b["trace"]]):
            raise ValueError("Pre/post faults not physically matched")
    return results


def compare(shadow,enforce):
    for name,f in FIXTURES.items():
        left,right=shadow[name],enforce[name]
        if "before" not in f:
            if left!=right:
                raise ValueError("Guard changed an unaffected branch")
        else:
            step=f["step"]
            if left["trace"][:step]!=right["trace"][:step]:
                raise ValueError("Different pre-write evidence")
            if len(left["events"])>=step:
                for key in ("expected","presented","plan_version","stage","attempt_id"):
                    if left["events"][step-1][key]!=right["events"][step-1][key]:
                        raise ValueError("Different presented command")


def group_run(env,x,mode):
    return {n:run(env,x,n,mode) for n in FIXTURES}


def seal_check(folder,protocol,mode,shadow=None):
    body=verified(folder/"receipt.json")
    expected=digest(shadow/"receipt.json") if shadow else None
    if (body["protocol"]!=digest(protocol/"protocol.json") or body["mode"]!=mode or
            body["raw"]!=digest(folder/"raw.jsonl.gz") or body["shadow"]!=expected or
            body["active"]!=sum(COUNTS.values()) or body["branches"]!=len(FIXTURES)*body["active"]):
        raise ValueError("Missing validation or detached data")
    return body


def collect(protocol,out,shadow=None):
    layouts=frozen(protocol)
    mode="enforce" if shadow else "shadow"
    if shadow:
        seal_check(shadow,protocol,"shadow")
    out.mkdir(parents=True,exist_ok=False)
    raw=out/"raw.jsonl.gz"
    reference=records(shadow/"raw.jsonl.gz") if shadow else [None]*len(layouts)
    steps,release,checked=0,0,0
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env, gzip.open(
            raw,"xt",encoding="utf8",compresslevel=1) as file:
        for i,(x,prior) in enumerate(zip(layouts,reference,strict=True),1):
            baseline=online(x) if not shadow else None
            group=group_run(env,x,mode)
            check_group(x,group,mode,baseline)
            if shadow:
                if prior["layout"]!=x:
                    raise ValueError("Unpaired input")
                compare(prior["runs"],group)
            clean=group["clean"]["events"]
            steps+=len(clean)
            release+=sum(e["stage"]=="release" for e in clean)
            checked+=sum(len(t["events"]) for t in group.values())
            record=dict(layout=x,runs=group)
            if baseline:
                record["baseline"]=baseline
            file.write(json.dumps(record,allow_nan=False,separators=(",",":"))+"\n")
            if i%8==0:
                print(mode,i,len(group)*i,flush=True)
    if not release:
        raise ValueError("No normal release observed")
    seal(out/"receipt.json",dict(mode=mode,active=len(layouts),branches=len(layouts)*len(FIXTURES),
         raw=digest(raw),protocol=digest(protocol/"protocol.json"),commands=checked,
         clean_commands=steps,clean_release=release,shadow=digest(shadow/"receipt.json") if shadow else None,
         completed=datetime.now().astimezone().isoformat()))


def summarize(rows):
    selected=[r for r in rows if r["shadow"]["reached"]]
    out=dict(total=len(rows),exposed=len(selected),skipped=len(rows)-len(selected))
    for mode in MODES:
        values=[r[mode] for r in selected]
        out[mode]=dict(**{k:sum(bool(v[k]) for v in values) for k in (
            "mismatches","restored","actuator_changes","touch","dual_at_table","loss","stable",
            "released","success","controlled","monitor_tick")},
            gate_blocked=sum(v["end"]=="gate_blocked" for v in values),
            all_success=sum(r[mode]["success"] for r in rows))
    out["avoided_touch"]=sum(bool(r["shadow"]["touch"]) and not r["enforce"]["touch"] for r in selected)
    out["prevented"]=sum(bool(r["shadow"]["touch"]) and r["enforce"]["controlled"] for r in selected)
    out["new_touch"]=sum(not r["shadow"]["touch"] and bool(r["enforce"]["touch"]) for r in selected)
    return out


def grade(protocol,shadow,enforce,out,replay=False):
    layouts=frozen(protocol)
    receipts=[seal_check(shadow,protocol,"shadow"),seal_check(enforce,protocol,"enforce",shadow)]
    rows=[]
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env:
        for i,(x,s,e) in enumerate(zip(layouts,records(shadow/"raw.jsonl.gz"),
                                      records(enforce/"raw.jsonl.gz"),strict=True),1):
            if s["layout"]!=x or e["layout"]!=x:
                raise ValueError("Layout mismatch")
            pair={}
            for mode,run_set in zip(MODES,(s,e)):
                group=run_set["runs"]
                pair[mode]=check_group(x,group,mode,run_set.get("baseline"))
                if replay and group_run(env,x,mode)!=group:
                    raise ValueError("Physics or decisions did not replay")
            compare(s["runs"],e["runs"])
            for name in FIXTURES:
                rows.append(dict(seed=x["seed"],stratum=x["stratum"],fixture=name,
                                 shadow=pair["shadow"][name],enforce=pair["enforce"][name]))
            if replay and i%8==0:
                print("Replayed",i,len(rows)*2,flush=True)
    out.mkdir(parents=True,exist_ok=False)
    write_jsonl(out/"cases.jsonl",rows)
    summary={n:summarize([r for r in rows if r["fixture"]==n]) for n in FIXTURES}
    write_json(out/"verification.json",dict(receipts=receipts,physical_replay=replay,
        comparisons=len(rows),by_fixture=summary,cases_sha256=digest(out/"cases.jsonl"),
        deployment="isolated only"))
    print("Paired",len(rows),"primary",summary["before_open"])


def pilot(out):
    old=HERE/"results/phase3-5-2-runs"
    if read(old/"receipt.json")["raw_sha256"]!=digest(old/"raw.jsonl.gz"):
        raise ValueError("Changed pilot data")
    record=next(records(old/"raw.jsonl.gz"))
    x=record["layout"]
    if x["seed"]!=2300003:
        raise ValueError("Unexpected pilot seed")
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env:
        groups=[group_run(env,x,m) for m in MODES]
        info={m:check_group(x,g,m,record["active"]) for m,g in zip(MODES,groups)}
        compare(*groups)
        keep=record["groups"]["open_66"]["keep"]
        if groups[0]["before_open"]["trace"][61:67]!=keep["trace"][:6]:
            raise ValueError("Previous step 66 fault not reproduced")
    out.mkdir(parents=True,exist_ok=False)
    write_json(out/"pilot.json",dict(layout=x,original_and_fault_matched=True,arms=info))
    print("Previous layout clean and faulty command matched",x["seed"])


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    choice=cli.add_mutually_exclusive_group(required=True)
    for flag in ("pilot","freeze","collect","grade"):
        choice.add_argument("--"+flag,action="store_true")
    for key in ("protocol","shadow","enforce","out"):
        cli.add_argument("--"+key,type=Path,required=key=="out")
    cli.add_argument("--replay",action="store_true")
    a=cli.parse_args()
    if a.pilot:
        pilot(a.out)
    elif a.freeze:
        freeze(a.out)
    elif a.collect and a.protocol and not a.enforce:
        collect(a.protocol,a.out,a.shadow)
    elif a.grade and a.protocol and a.shadow and a.enforce:
        grade(a.protocol,a.shadow,a.enforce,a.out,a.replay)
    else:
        cli.error("Use --protocol for collection; add --shadow for enforcement; grade both folders.")
