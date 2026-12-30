"""Compare four first denials on the same sealed diagnostic trajectories."""
import argparse
from collections import Counter
from math import dist,hypot
from pathlib import Path
from statistics import median

import arm
from audit_online import read,records
from audit_routes import digest
from demo import write_json,write_jsonl
from grade_holdout import physical,public
from harness.checkpoints import OnlineCheckpointTask
from harness.contracts import TaskSpec
from harness.route_score import score_route
from harness.skills import Cursor
from lower_shadow import MODES,observe
from lower_trials import fixtures,frozen,intervention
from route_versions import verified


def truth(ticks,placed):
    """Physical label only. No fixture name, thresholds, planning choices or denials."""
    fingers,table=ticks["fingers"],ticks["table"]
    if (len(fingers)!=120 or len(table)!=120 or not set(fingers)<={0,1,2}
            or not all(type(t) is bool for t in table)):
        raise ValueError("Missing or invalid contact samples")
    touchdown=next((i for i,t in enumerate(table,1) if t),None)
    air=fingers[:touchdown-1] if touchdown is not None else fingers
    detach=next((i+1 for i in range(len(air)-4) if air[i:i+5]==[0]*5),None)
    recontact=None
    if detach is not None:
        label="loss"
        recontact=next((i for i,v in enumerate(air,1) if i>detach and v==2),None)
        detail="recontact" if recontact else "table_without_regrip" if touchdown else "still_air"
    elif all(f==2 for f in fingers) and touchdown is None and placed:
        label=detail="secure"
    else:
        label="ambiguous"
        detail="early_table" if touchdown else "intermittent" if min(fingers)<2 else "end_failed"
    return dict(label=label,detail=detail,detach_tick=detach,table_tick=touchdown,
                recontact_tick=recontact,placed=placed,no_finger_ticks=fingers.count(0))


def timing(event,physical_label,start):
    """Times are relative to observation 60. End of step 61 is tick 20, not tick 1."""
    alarm=event["step"] if event else None
    tick=(alarm-60)*20 if event else None
    table,detach=physical_label["table_tick"],physical_label["detach_tick"]
    label=physical_label["label"]
    prior=bool(start and event and alarm<start)
    lead=delay=None
    if label=="secure":
        status="false_stop" if event else "pass"
    elif label=="ambiguous":
        status="unscored"
    elif prior:
        status="prior"
    elif not event:
        status="miss"
    else:
        delay=2*(tick-detach)
        if table is not None:
            lead=2*(table-tick)
        status="late" if lead is not None and lead<=0 else "timely"
    return dict(status=status,alarm=alarm,reason=event["reason"] if event else None,
                prior=prior,lead_ms=lead,delay_ms=delay)


def summarize(rows):
    out=dict(n=len(rows),starts=len({r["seed"] for r in rows}),
             labels=Counter(r["truth"]["label"] for r in rows),
             details=Counter(r["truth"]["detail"] for r in rows),
             terminal_success=sum(r["truth"]["placed"] for r in rows),
             loss_but_placed=sum(r["truth"]["label"]=="loss" and r["truth"]["placed"] for r in rows))
    for k in MODES:
        items=[r[k] for r in rows]
        counts=Counter(i["status"] for i in items)
        lead=[i["lead_ms"] for i in items if i["status"]=="timely" and i["lead_ms"] is not None]
        delay=[i["delay_ms"] for i in items if i["status"]=="timely"]
        out[k]=dict(counts=counts,reasons=Counter(i["reason"] for i in items if i["reason"]),
                    positives_after_prior=out["labels"]["loss"]-counts["prior"],
                    late_or_missed=counts["late"]+counts["miss"],before_table=len(lead),
                    median_lead_ms=median(lead) if lead else None,
                    median_delay_ms=median(delay) if delay else None)
    return out


def validate_branch(x,active,fixture,branch,clean):
    trace=active["trace"][:61]+branch["trace"]
    spec=OnlineCheckpointTask.from_task(TaskSpec("place",tuple(x["goal_xyz"]),trace[0]["block"][2],80))
    before=fixture["start"] or 76
    if (len(trace)!=76 or trace[61:before]!=clean["trace"][:before-61]
            or trace[:min(before,len(active["trace"]))]!=active["trace"][:before]):
        raise ValueError("Unpaired branch")
    cursor=Cursor.start("Place",spec,public(trace[60]))
    for i,(row,cmd,a) in enumerate(zip(branch["trace"],branch["commands"],branch["actions"],strict=True),61):
        proposed=cursor.propose(public(trace[i-1]))
        expected=intervention(proposed,fixture,i).tolist()
        if (row["step"]!=i or row["stage"]!=cursor.move.stage or row["goal"]!=x["goal_xyz"]
                or a["step"]!=i or a["stage"]!=row["stage"] or proposed.tolist()!=cmd
                or row["action"]!=expected or a["applied_action"]!=expected or a["requested_action"]!=expected):
            raise ValueError("Command differs outside assigned fixture")
        cursor=cursor.advance(public(row))
        if i<=66:
            for k in ("fingers","table"):
                if branch["ticks"][k][(i-60)*20-1]!=row[k]:
                    raise ValueError("Tick mismatch")
    offline=score_route(spec,active["result"]["route"]["order"],trace,arm.evaluate("place",trace,"plan_complete"))
    if any(branch["result"][k]!=offline[k] for k in ("checks","success","steps","final_error_m")):
        raise ValueError("Terminal score changed")
    calculated=observe(((r["stage"],public(r)) for r in trace[:67]),spec)
    if branch["shadow"]!=calculated:
        raise ValueError("Shadow decisions diverged")
    if fixture["kind"]=="clean":
        gate=active["checks"][-1]["gate"]
        event=calculated["first"]["current"]
        if (bool(gate)!=bool(event) or (event and (gate["allow"] or gate["reason"]!=event["reason"]
                or event["step"]!=active["result"]["steps"])) or
                any(d["decisions"]["current"]["allow"]!=active["checks"][d["step"]]["gate"]["allow"]
                    for d in calculated["samples"] if "current" in d["decisions"])):
            raise ValueError("Clean shadow failed to reproduce active Gate")
    actual=truth(branch["ticks"],offline["success"])
    samples=[r["delta_m"] for r in calculated["samples"][1:]]
    return dict(seed=x["seed"],stratum=x["stratum"],fixture=fixture["name"],kind=fixture["kind"],
                start=fixture["start"],order=active["result"]["route"]["order"],truth=actual,
                peak_xy_mm=max(v["xy"] for v in samples)*1000,
                peak_z_mm=max(abs(v["z"]) for v in samples)*1000,
                peak_open_mm=max(abs(v["opening"]) for v in samples)*1000,
                **{k:timing(calculated["first"][k],actual,fixture["start"]) for k in MODES})


def sealed(protocol,source):
    layouts=frozen(protocol)
    manifest=verified(source/"manifest.json")
    receipt=read(source/"receipt.json")
    if (manifest["layouts"]!=layouts or manifest["fixtures"]!=fixtures()
            or manifest["protocol_sha256"]!=digest(protocol/"protocol.json")
            or receipt["manifest_sha256"]!=digest(source/"manifest.json")
            or receipt["raw_sha256"]!=digest(source/"raw.jsonl.gz") or len(layouts)!=receipt["active"]):
        raise ValueError("Unsealed logs")
    return layouts,receipt


def grade(protocol,source,out):
    layouts,receipt=sealed(protocol,source)
    rows,unavailable=[],[]
    active_success=0
    for x,r in zip(layouts,records(source/"raw.jsonl.gz"),strict=True):
        active,b=r["active"],r["branches"]
        physical(x,active)
        active_success+=active["result"]["success"]
        if x!=r["layout"]:
            raise ValueError("Frozen input changed")
        if not b and len(active["trace"])<=61:
            unavailable.append(x["seed"])
            continue
        if list(b)!=[f["name"] for f in fixtures()]:
            raise ValueError("Missing diagnostics")
        for f in fixtures():
            rows.append(validate_branch(x,active,f,b[f["name"]],b["clean"]))
    if len(rows)!=receipt["branches"]:
        raise ValueError("Incomplete matrix")
    def grouped(key):
        return {k:summarize([r for r in rows if key(r)==k]) for k in sorted({key(r) for r in rows})}
    common=[r for r in rows if r["truth"]["label"]=="loss" and not any(r[k]["prior"] for k in MODES)]
    revised={}
    for k in MODES[1:]:
        previous=[r for r in common if r["current"]["status"]=="timely"]
        revised[k]=dict(previously_timely=len(previous),
            newly_late_or_missed=sum(r[k]["status"]!="timely" for r in previous),
            later_but_timely=sum(r[k]["status"]=="timely" and r[k]["alarm"]>r["current"]["alarm"] for r in previous),
            newly_timely=sum(r[k]["status"]=="timely" and r["current"]["status"]!="timely" for r in common))
    out.mkdir(parents=True,exist_ok=False)
    write_jsonl(out/"cases.jsonl",rows)
    data=dict(**receipt,active_success=active_success,pre_lower_exclusions=unavailable,
              overall=summarize(rows),groups=grouped(lambda r:r["kind"]),
              fixtures=grouped(lambda r:r["fixture"]),detail=grouped(lambda r:r["truth"]["detail"]),
              clean_strata={g:summarize([r for r in rows if r["kind"]=="clean" and r["stratum"]==g])
                            for g in sorted({x["stratum"] for x in layouts})},
              same_window=summarize(common),paired_risk=revised,
              clean_matches=sum(r["kind"]=="clean" for r in rows),ticks=len(rows)*120,
              cases_sha256=digest(out/"cases.jsonl"),action="shadow_only")
    write_json(out/"verification.json",data)
    print(data["overall"],revised)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ("protocol","source","out"):
        cli.add_argument("--"+k,type=Path,required=True)
    grade(**vars(cli.parse_args()))
