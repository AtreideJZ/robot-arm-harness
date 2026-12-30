"""Separate CPU simulation after 3.4 scoring. Preserve every actual terminal gate."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from demo import write_json
from harness.checkpoints import OnlineCheckpointTask
from harness.fetch import open_fetch
from harness.route_score import score_route
from harness.skills import Cursor
from holdout_routes import ARMS
from route_versions import resolve


def follow(layout, run):
    stop = run["result"]["steps"]
    if (run["checks"][-1]["gate"]!={"allow":False,"reason":"possible_slip"}
            or run["trace"][-1]["stage"]!="lower" or not 61<=stop<=66):
        raise ValueError("Only the already selected table Place skill is in scope")
    actions = []
    with open_fetch("place",layout["seed"],goal_xy=layout["goal_xy"],max_steps=80,events=actions) as sim:
        spec = OnlineCheckpointTask.from_task(sim.spec)
        for r in run["trace"][1:61]:
            sim.step(r["stage"],r["action"],target_id=r.get("target_id"))
        # Isolated counterfactual. Reconstruct the same skill at 60, including its measured
        # start. No new plan or data are passed to the graded episode or the release.
        cursor = Cursor.start("Place",spec,sim.observation)
        while cursor:
            nxt = sim.step(cursor.move.stage,cursor.propose(sim.observation))
            cursor = cursor.advance(nxt.obs)
    base,trace = sim.result("plan_complete")
    if (trace[:stop+1]!=run["trace"] or actions[:stop]!=run["actions"] or len(trace)!=76):
        raise ValueError("Counterfactual prefix did not reproduce")
    order = run["result"]["route"]["order"]
    score = score_route(spec,order,trace,base)
    tail = trace[61:67]
    summary = dict(seed=layout["seed"], order=order, blocked_after=stop,
                   verified_observations=stop+1, task_success=run["result"]["success"],
                   diagnostic_success=score["success"], final_error_m=score["final_error_m"],
                   drift_at_stop_m=run["checks"][-1]["monitor"]["drift_m"],
                   fingers_during_lower=[r["fingers"] for r in tail],
                   contact_before_open=all(r["fingers"]==2 for r in tail),
                   first_open=next(r["step"] for r in trace if r["stage"]=="release"),
                   table_before_open=any(r["table"] for r in tail))
    return dict(summary=summary,result=score,trace=trace,actions=actions)


def diagnose(source,release,out):
    resolve(release)
    raw = source/"raw.jsonl.gz"
    if digest(raw)!=read(release/"assessment.json")["evidence"]["raw"]:
        raise ValueError("Unexpected raw archive")
    out.mkdir(parents=True,exist_ok=False)
    logs = out/"diagnostic.jsonl.gz"
    totals,summary = Counter(),[]
    with gzip.open(logs,"xt",encoding="utf8") as stream:
        for r in records(raw):
            branches = {k:r[k] for k in ARMS}
            for last,pair in r["hard"].items():
                branches.update({last+"_last/"+k:v for k,v in pair.items()})
            groups = {}
            for key,run in branches.items():
                if run["result"]["end_reason"]!="gate_blocked":
                    continue
                totals[key]+=1
                group = groups.setdefault(run["result"]["route"]["order"],[])
                if group and any(branches[group[0]][k]!=run[k] for k in ("trace","actions")):
                    raise ValueError("Cannot pool different physical executions")
                group.append(key)
            for keys in groups.values():
                branch = follow(r["layout"],branches[keys[0]])
                branch["summary"]["sources"]=keys
                stream.write(json.dumps(branch,allow_nan=False)+"\n")
                summary.append(branch["summary"])
    write_json(out/"verification.json",dict(scope="diagnostic only, no effect on release or task scores",
               blocked_by_arm=totals, distinct_stops=len(summary), diagnostic_success=sum(
               x["diagnostic_success"] for x in summary), continuous_two_finger_lower=sum(
               x["contact_before_open"] for x in summary), reports=summary,
               receipt_sha256=digest(release/"release.json"),source_sha256=digest(raw),
               script_sha256=digest(Path(__file__)),diagnostic_sha256=digest(logs)))


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("source","release","out"):
        cli.add_argument("--"+k,type=Path,required=True)
    diagnose(**vars(cli.parse_args()))
