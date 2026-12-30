"""Frozen 3.5.2 paired intervention trials. Separate from the production scheduler."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path
from statistics import median

import gymnasium as gym

import arm
from audit_online import read, records
from audit_routes import digest
from cadence import encode, observe
from cadence_trials import inputs, previous, design
from demo import HERE, write_json, write_jsonl
from experience_data import A, B, online
from grade_holdout import physical, public
from harness.experience import identifier
from harness.skills import Cursor
from holdout_routes import endpoint
from interrupt import ARMS, CONDITIONS, ORACLE, PRIMARY, arms_for, assess, rollout, task
from lower_trials import COUNTS, intervention
from route_versions import seal, verified

OLD = HERE/"results/phase3-5-1-design"
FIRST, LIMIT = 2300000, 2800000


def contract():
    prior = design()
    return dict(version="interrupt-v1", previous=digest(OLD/"protocol.json"),
        runtime=prior["runtime"],sources={**prior["sources"], **{k:digest(HERE/k)
            for k in ("interrupt.py","interrupt_trials.py")}},
        seeds=[FIRST,LIMIT],counts=COUNTS,geometry=prior["strategy"],
        task="place",planner=prior["planner"],max_steps=80,
        tick_ms=2,control_ms=40,monitor="axes_grip",interval_ms=10,
        primary=PRIMARY,fixtures=CONDITIONS,arms=list(ARMS),
        response="Only first alarm, after sampled tick, before next tick; no override at command boundary.",
        keep="Original command throughout. Continue Place feedback on all branches.",
        stop="Retarget wrist translation to current wrist only; preserve finger and rotation targets.",
        close="Replace grip with Fetch -1, preserve wrist targets. Original feedback resumes next command.",
        locked="Negative control: discard emergency close, latch open until original next command.",
        known_onset=ORACLE, diagnostics="Preset response time from known open_66 onset, no sensor claim.",
        primary_score="Paired prevention: reference touched by tick 120; intervention has no such touch, "
                      "last 5 ticks dual contact, release alignment <=25mm, planned opening with detached "
                      "fingers last 5 release ticks and table at step 69, original terminal placement passes.",
        recovery="A zero-finger tick followed by sustained dual contact at end without early table",
        secondary="Record early table, first zero, continuous dual contact, end hold, planned release, "
                  "placement, regressions and normal interruptions separately. Ticks at 2ms.",
        decision="Isolated simulation only. No change in deployed controller; include every entered layout.")


def old_starts():
    seen = previous()
    seen.update(x["start_id"] for x in inputs(OLD))
    if len(seen)!=460:
        raise ValueError("Incomplete prior split")
    return seen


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


def check(active,name,mode,b,ref):
    steps,stream,ticks=b["trace"],b["stream"],b["ticks"]
    anchor=public(active["trace"][21])
    alarm=observe(anchor,stream)["10"]["axes_grip"]
    if b["alarm"]!=alarm or (mode not in ORACLE and alarm!=ref["alarm"]):
        raise ValueError("Detector differs from frozen 10 ms reference")
    if set(ticks)!={"fingers","table","width","z"} or any(len(v)!=180 for v in ticks.values()):
        raise ValueError("Missing physics tick")
    if len(steps)!=15 or len(b["commands"])!=15:
        raise ValueError("Missing action")
    before=public(active["trace"][60])
    cursor=Cursor.start("Place",task(active),before)
    for i,r in enumerate(steps,61):
        cmd=cursor.propose(before)
        if (r["step"]!=i or r["stage"]!=cursor.move.stage or b["commands"][i-61]!=cmd.tolist()
                or r["action"]!=intervention(cmd,CONDITIONS[name],i).tolist()
                or r["goal"]!=list(anchor.goal_xyz_m)):
            raise ValueError("Changed Place command")
        if i<=69:
            for k in ("fingers","table"):
                if r[k]!=ticks[k][(i-60)*20-1]:
                    raise ValueError("Contact mismatch")
        before=public(r)
        if i<=66 and stream[(i-60)*4-1]!=encode(20*(i-60),before):
            raise ValueError("Boundary mismatch")
        cursor=cursor.advance(before)
    if name=="clean" and mode=="keep" and steps[:len(active["trace"])-61]!=active["trace"][61:]:
        raise ValueError("Active prefix changed")
    change=b["response"]
    at=ORACLE.get(mode)
    if mode not in ORACLE and mode!="keep" and alarm and alarm["tick"]%20:
        at=alarm["tick"]
    if at is None:
        if change or b!=ref:
            raise ValueError("Changed without a response")
    else:
        if (not change or change["tick"]!=at or change["first_affected_tick"]!=at+1
                or change["request"]!=("stop" if mode=="stop" else "close")
                or change["applied"]!=(mode!="locked")):
            raise ValueError("Out-of-window response")
        a,z=change["before"],change["after"]
        if (a["quat"]!=z["quat"] or (mode=="stop" and a["grip"]!=z["grip"])
                or (mode!="stop" and a["xyz"]!=z["xyz"])
                or (mode=="locked" and a!=z)
                or (mode not in ("stop","locked") and max(z["grip"])>=0)):
            raise ValueError("Wrong response channel")
        if (steps[:at//20]!=ref["trace"][:at//20]
                or b["commands"][:at//20+1]!=ref["commands"][:at//20+1]
                or stream[:at//5]!=ref["stream"][:at//5]
                or any(v[:at]!=ref["ticks"][k][:at] for k,v in ticks.items())):
            raise ValueError("Different pre-response state")
        if mode=="locked" and any(b[k]!=ref[k] for k in ("ticks","trace","stream","commands")):
            raise ValueError("Locked actuator changed trajectory")
    return dict(alarm=alarm,response=change,**assess(active,b))


def paired(active,groups):
    if list(groups)!=list(CONDITIONS):
        raise ValueError("Missing conditions")
    out={}
    for name,arms in groups.items():
        if list(arms)!=list(arms_for(name)):
            raise ValueError("Missing intervention arm")
        ref=arms["keep"]
        initial=CONDITIONS[name]["start"] or 76
        clean=groups["clean"]["keep"]
        if (ref["trace"][:initial-61]!=clean["trace"][:initial-61]
                or ref["commands"][:initial-60]!=clean["commands"][:initial-60]):
            raise ValueError("Different pre-fault command or trajectory")
        out[name]={m:check(active,name,m,b,ref) for m,b in arms.items()}
    return out


def matrix(env,x,active):
    return {n:{m:rollout(env,x,active,n,m) for m in arms_for(n)} for n in CONDITIONS}


def pilot(out):
    source=HERE/"results/phase3-5-1-runs"
    archive=source/"raw.jsonl.gz"
    if digest(archive)!=read(source/"receipt.json")["raw_sha256"]:
        raise ValueError("Changed pilot archive")
    r=next(records(archive))
    if r["layout"]["seed"]!=1700001:
        raise ValueError("Different pilot")
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env:
        groups=matrix(env,r["layout"],r["active"])
    rows=paired(r["active"],groups)
    for n,g in groups.items():
        baseline,old=g["keep"],r["branches"][n]
        if (baseline["trace"]!=old["trace"] or baseline["stream"]!=old["dense"]["stream"]
                or baseline["commands"]!=old["commands"] or
                any(baseline["ticks"][k][:120]!=v for k,v in old["ticks"].items())):
            raise ValueError("3.5.1 reference did not reproduce")
    out.mkdir(parents=True,exist_ok=False)
    write_json(out/"pilot.json",dict(seed=1700001,baseline_matches=len(groups),data=rows))
    print("Previous trajectory, commands and sampling verified:",len(groups))


def collect(protocol,out):
    layouts=frozen(protocol)
    out.mkdir(parents=True,exist_ok=False)
    seal(out/"manifest.json",dict(created=datetime.now().astimezone().isoformat(),
        protocol_sha256=digest(protocol/"protocol.json"),layouts=layouts))
    raw=out/"raw.jsonl.gz"
    total=0
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env, gzip.open(
            raw,"xt",encoding="utf8",compresslevel=1) as file:
        for i,x in enumerate(layouts,1):
            active=online(x)
            data={}
            if len(active["trace"])>61 and active["trace"][61]["stage"]=="lower":
                data=matrix(env,x,active)
                paired(active,data)
                total+=sum(map(len,data.values()))
            file.write(json.dumps(dict(layout=x,active=active,groups=data),allow_nan=False)+"\n")
            if i%8==0:
                print(i,"active",total,"physical branches",flush=True)
    write_json(out/"receipt.json",dict(active=len(layouts),branches=total,
        manifest_sha256=digest(out/"manifest.json"),raw_sha256=digest(raw)))


def sealed(protocol,source):
    layouts=frozen(protocol)
    manifest=verified(source/"manifest.json")
    receipt=read(source/"receipt.json")
    if (manifest["layouts"]!=layouts or manifest["protocol_sha256"]!=digest(protocol/"protocol.json")
            or receipt["manifest_sha256"]!=digest(source/"manifest.json")
            or receipt["raw_sha256"]!=digest(source/"raw.jsonl.gz") or receipt["active"]!=len(layouts)):
        raise ValueError("Changed archive")
    return layouts,receipt


def summary(rows):
    if not rows:
        return dict(n=0)
    output=dict(n=len(rows))
    for mode in rows[0]["arms"]:
        pairs=[(r["arms"]["keep"],r["arms"][mode]) for r in rows]
        items=[i for _,i in pairs]
        counts={k:sum(bool(i[k]) for i in items) for k in (
            "alarm","response","early_table","stable_before_release","continuous_dual",
            "aligned","released","placed","recovered","controlled")}
        def spread(vals):
            return [min(vals),median(vals),max(vals)] if vals else None
        output[mode]=dict(**counts,applied=sum(bool(i["response"] and i["response"]["applied"]) for i in items),
            zero_finger=sum(i["first_zero_tick"] is not None for i in items),
            loss_10ms=sum(i["truth"]["label"]=="loss" for i in items),
            avoided_touch=sum(a["early_table"] and not b["early_table"] for a,b in pairs),
            rescued=sum(a["early_table"] and b["controlled"] for a,b in pairs),
            new_touch=sum(not a["early_table"] and b["early_table"] for a,b in pairs),
            lost_controlled=sum(a["controlled"] and not b["controlled"] for a,b in pairs),
            gained_controlled=sum(not a["controlled"] and b["controlled"] for a,b in pairs),
            first_touch_ms=spread([2*i["first_table_tick"] for i in items if i["first_table_tick"]]),
            alarm_ms=spread([2*i["alarm"]["tick"] for i in items if i["alarm"]]),
            response_ms=spread([2*i["response"]["tick"] for i in items if i["response"]]),
            width_at_release_mm=spread([i["width_at_release_mm"] for i in items]))
    return output


def grade(protocol,source,out,replay=False):
    layouts,receipt=sealed(protocol,source)
    rows,skipped=[],[]
    successes=count=0
    with gym.make(arm.ENV_ID,render_mode=None,max_episode_steps=80) as env:
        for i,(x,r) in enumerate(zip(layouts,records(source/"raw.jsonl.gz"),strict=True),1):
            if x!=r["layout"]:
                raise ValueError("Different layout")
            active,groups=r["active"],r["groups"]
            physical(x,active)
            successes+=active["result"]["success"]
            if not groups and len(active["trace"])<=61:
                skipped.append(x["seed"])
                continue
            checks=paired(active,groups)
            if replay and matrix(env,x,active)!=groups:
                raise ValueError("Physical replay differed")
            for name,arms in checks.items():
                count+=len(arms)
                rows.append(dict(seed=x["seed"],stratum=x["stratum"],fixture=name,
                    active_steps=active["result"]["steps"],active_success=active["result"]["success"],
                    order=active["result"]["route"]["order"],arms=arms))
            if replay and i%8==0:
                print("Replayed",i,count,flush=True)
    if count!=receipt["branches"]:
        raise ValueError("Incomplete trials")
    out.mkdir(parents=True,exist_ok=False)
    write_jsonl(out/"cases.jsonl",rows)
    data=dict(**receipt,active_success=successes,skipped=skipped,physical_replay=replay,
        cases_sha256=digest(out/"cases.jsonl"),
        by_fixture={n:summary([r for r in rows if r["fixture"]==n]) for n in CONDITIONS},
        reached_last=summary([r for r in rows if r["fixture"]==PRIMARY and r["active_steps"]>=66]),
        action="isolated only")
    write_json(out/"verification.json",data)
    print("Verified",count,"branches",successes,"normal active successes")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    action=cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--pilot",action="store_true")
    action.add_argument("--freeze",action="store_true")
    action.add_argument("--collect",type=Path)
    action.add_argument("--grade",type=Path)
    cli.add_argument("--protocol",type=Path)
    cli.add_argument("--replay",action="store_true")
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if args.pilot:
        pilot(args.out)
    elif args.freeze:
        freeze(args.out)
    elif args.collect:
        collect(args.collect,args.out)
    elif args.protocol:
        grade(args.protocol,args.grade,args.out,args.replay)
    else:
        cli.error("--grade requires --protocol")
