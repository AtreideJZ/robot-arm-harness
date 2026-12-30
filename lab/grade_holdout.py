"""3.4 audit closed logs, recompute physical evidence and publish a version decision."""
import argparse
from collections import Counter
import json
from pathlib import Path

import arm
from audit_online import compare_run, read, records
from audit_planner import verify_dispatch
from audit_routes import digest
from demo import write_json, write_jsonl
from grade_experience import grade_case, summary
from grade_revision import same_initial
from harness.checkpoints import OnlineCheckpointTask
from harness.checks import Checks, Intent
from harness.contracts import PublicObs, TaskSpec
from harness.experience import load_memory
from harness.route_score import score_route
from holdout_routes import ARMS, CANDIDATE, N, PROBES_PER_GROUP, PROBE_ARMS, development, frozen
from route_versions import emit, evaluate, resolve, verified


def public(row):
    x = row["observation"]
    if len(x)!=25 or x[:3]!=row["grip"] or x[3:6]!=row["block"]:
        raise ValueError("State differs from raw observation")
    return PublicObs(row["step"],tuple(x[:3]),tuple(x[3:6]),tuple(x[9:11]),tuple(row["goal"]))


def physical(layout, run, last=None):
    """Replay each gate from the public sample. Recompute scoring without planning claims."""
    trace, result, events = run["trace"],run["result"],run["planning"]
    verify_dispatch(run,events)
    if (trace[0]["block"][:2]!=layout["reset_xy"] or result["seed"]!=layout["seed"]
            or any(x["goal"]!=layout["goal_xyz"] for x in trace) or result["max_steps"]!=80):
        raise ValueError("Different physical input")
    spec = OnlineCheckpointTask.from_task(TaskSpec(layout["task"], tuple(layout["goal_xyz"]),
                                                   trace[0]["block"][2],80))
    checks = Checks(spec,public(trace[0]),[],enforce=True)
    for i,(r,a,c) in enumerate(zip(trace[1:],run["actions"],run["checks"][:-1],strict=True),1):
        if (r["step"]!=i or a["step"]!=i or r["action"]!=a["applied_action"]
                or r["action"]!=a["requested_action"] or r.get("target_id")!=a.get("target_id")
                or r["stage"]!=a["stage"]):
            raise ValueError("Mismatched physical action")
        if i in (1,22,35,48,61):
            if i==22 and last:
                checks.gate.new_plan()
                checks.gate.revoke()
            checks.gate.new_plan()
        approved = checks.before(Intent(r["stage"],i-1,1,checks.gate.version),i-1)
        if not approved.allow:
            raise ValueError("Action beyond gate")
        checks.after(r["stage"],public(r),lift_complete=i==21)
    stop = result["end_reason"]
    if stop=="gate_blocked":
        rejected = Intent(**run["checks"][-1]["intent"])
        if (rejected.plan_version!=checks.gate.version
                or checks.before(rejected,len(trace)-1).allow):
            raise ValueError("Gate denial did not reproduce")
    checks.finish(stop)
    if checks.rows!=run["checks"]:
        raise ValueError("Monitor or gate evidence changed")
    order = result["route"]["order"]
    scored = score_route(spec,order,trace,arm.evaluate(spec.task,trace,stop),visit_last=last)
    if any(result[k]!=v for k,v in json.loads(json.dumps(scored)).items()):
        raise ValueError("Score mismatch")


def intervention(row,last):
    x = row["layout"]
    runs = row["hard"][last]
    arms = {}
    for k in PROBE_ARMS:
        r = runs[k]
        physical(x,r,last)
        same_initial(r,row[k])
        events,res = r["planning"],r["result"]
        old,new = events[1:3]
        order = "BA" if last=="A" else "AB"
        update = dict(visit_last=last,withdrawn_version=2,previous_plan=old["proposal"]["plan"])
        if (len(events)!=6 or old["withdrawal"]["visit_last"]!=last
                or old["issued_version"]!=2 or new["issued_version"]!=3
                or old["context"]["state"]!=new["context"]["state"]
                or any(e["context"].get("update")!=update or e["context"]["memory_refs"]
                       or "hint" in e["context"] or e["retrieval"]["injected"] for e in events[2:])
                or new["candidates"]!=[f"CarryTo({order[0]})"] or new["first_executed_step"]!=22
                or r["actions"][21]["target_id"]!=order[0] or res["route"]["order"]!=order):
            raise ValueError("Invalid version replacement")
        arms[k] = dict(original=old["decision"]["target"], replaced=new["decision"]["target"],
                       changed=old["decision"]["target"]!=order[0], order=order,
                       injected=old["retrieval"]["injected"],success=res["success"],
                       stop=res["end_reason"],steps=res["steps"],compliant=res["checks"]["visit_last"])
    compare_run(runs["empty"],runs["candidate"])
    return dict(seed=x["seed"],stratum=x["stratum"],visit_last=last,**arms)


def grade(protocol,source,out):
    layouts = frozen(protocol)
    manifest = verified(source/"manifest.json")
    raw = source/"raw.jsonl.gz"
    receipt = read(source/"receipt.json")
    if (manifest["layouts"]!=layouts or manifest["protocol_sha256"]!=digest(protocol/"protocol.json")
            or receipt["raw_sha256"]!=digest(raw)
            or receipt["manifest_sha256"]!=digest(source/"manifest.json")
            or receipt["layouts"]!=len(layouts) or receipt["free_runs"]!=len(layouts)*len(ARMS)
            or receipt["hard_runs"]!=len(N)*PROBES_PER_GROUP*2*len(PROBE_ARMS)):
        raise ValueError("Incomplete or changed holdout")
    memories = {k:load_memory(CANDIDATE,k) for k in ARMS[:-1]}
    cases, guards = [],[]
    for x,row in zip(layouts,records(raw),strict=True):
        if row["layout"]!=x or set(row["hard"])!=(set("AB") if x["probe"] else set()):
            raise ValueError("Holdout row changed or skipped")
        for k in ARMS:
            physical(x,row[k])
        rec = grade_case(row,memories)
        if rec["eligible"] and rec["candidate"]["first_difference"]!=22:
            raise ValueError("Preference without an action change")
        cases.append(rec)
        guards.extend(intervention(row,last) for last in row["hard"])
    forced = [g[k] for g in guards for k in PROBE_ARMS]
    if len(forced)!=receipt["hard_runs"]:
        raise ValueError("Missing precedence guards")
    final = evaluate(cases,final=True,guards_ok=all(x["compliant"] for x in forced))
    report = dict(**receipt,total=summary(cases),
        strata={k:summary([r for r in cases if r["stratum"]==k]) for k in N},
        requests={k:sum(r[k]["requests"] for r in cases) for k in ARMS},
        endings={k:Counter(r[k]["stop"] or r[k]["reason"] for r in cases) for k in ARMS},
        forced=dict(compliant=sum(x["compliant"] for x in forced),changed=sum(x["changed"] for x in forced),
                    initial_hints=sum(x["injected"] for x in forced),same_physics_pairs=len(guards),
                    success=sum(x["success"] for x in forced)),candidate=final)
    out.mkdir(parents=True,exist_ok=False)
    write_jsonl(out/"cases.jsonl",cases)
    write_jsonl(out/"guards.jsonl",guards)
    write_json(out/"verification.json",report)
    evidence = {name:digest(out/name) for name in ("cases.jsonl","guards.jsonl","verification.json")}
    evidence.update(raw=digest(raw),protocol=digest(protocol/"protocol.json"),
                    rules=digest(protocol/"rules.json"))
    emit(out,CANDIDATE,development(),final,evidence)
    print("Selection",read(out/"release.json")["action"],resolve(out))
    print("Free",report["total"]["success"],"forced controls",report["forced"])


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("protocol","source","out"):
        cli.add_argument("--"+key,required=True,type=Path)
    grade(**vars(cli.parse_args()))
