"""3.8 grade paired current/candidate episodes and require a gain with zero regressions."""
import argparse
from collections import Counter
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from capability_baseline import frozen as frozen_train
from capability_grade import audit_plan, first_anomaly, initial_order
from demo import write_json, write_jsonl
from evolution_monitor import physical
from evolution_suite import frozen


def run_metrics(layout, run, config):
    physical(layout, run, config)
    result = run["result"]
    initial = initial_order(run["planning"])
    last = layout["visit_last"]
    required = "BA" if last == "A" else "AB" if last == "B" else result["route"]["order"]
    audit_plan(run["planning"], last, initial, required)
    return dict(success=result["success"], end_reason=result["end_reason"], steps=result["steps"],
                sim_seconds=result["sim_seconds"], wall_seconds=run["wall_seconds"],
                requests=len(run["planning"]), carry_xy_m=result["route"]["carry_xy_m"],
                final_error_m=result["final_error_m"], order=result["route"]["order"],
                gate_reason=(run["checks"][-1]["gate"] or {}).get("reason"),
                checkpoint_compliant=len(result["route"]["visits"]) >= 2 and all(
                    v["matched_ids"] and v["reached"] for v in result["route"]["visits"][:2]),
                carried_in_air=result["checks"]["carried_in_air"],
                visit_last_compliant=result["checks"].get("visit_last") if last else None,
                first_anomaly=first_anomaly(run), failed_checks=[k for k,v in result["checks"].items() if not v])


def summarize(rows, key):
    groups = {}
    for task in sorted({r["layout"]["key"] for r in rows}):
        selected = [r for r in rows if r["layout"]["key"] == task]
        groups[task] = dict(instances=len(selected), current=sum(r[key]["success"] for r in selected),
                            gained=sum(r["gained"] for r in selected), lost=sum(r["lost"] for r in selected))
    return groups


def grade(protocol, source, candidate, out):
    manifest = read(source/"manifest.json")
    receipt = read(source/"receipt.json")
    raw = source/"raw.jsonl.gz"
    card = read(candidate)
    if (receipt["manifest_sha256"] != digest(source/"manifest.json")
            or receipt["raw_sha256"] != digest(raw)
            or manifest["candidate_sha256"] != digest(candidate)
            or manifest["config"] != card["selected"]["config"]):
        raise ValueError("Changed paired archive or candidate")
    config = card["selected"]["config"]
    layouts = frozen_train(protocol) if manifest["split"] == "train" else frozen(protocol, candidate)
    if manifest["layouts"] != layouts or receipt["instances"] != len(layouts) \
            or receipt["runs"] != 2*len(layouts):
        raise ValueError("Missing paired instances")
    old = {}
    if manifest["split"] == "train":
        old = {r["layout"]["seed"]:r["run"] for r in records(
            Path("results/phase3-7-runs/raw.jsonl.gz"))}
    cases = []
    for i, (layout, row) in enumerate(zip(layouts, records(raw), strict=True), 1):
        if row["layout"] != layout or set(row["runs"]) != {"current", "candidate"}:
            raise ValueError("Changed or incomplete pair")
        current, candidate_run = row["runs"]["current"], row["runs"]["candidate"]
        if current["trace"][:61] != candidate_run["trace"][:61] \
                or current["actions"][:60] != candidate_run["actions"][:60]:
            raise ValueError("Candidate changed the prefix before lowering")
        if manifest["split"] == "train":
            reference = old[layout["seed"]]
            if any(current[k] != reference[k] for k in ("result", "trace", "actions", "decisions", "checks")):
                raise ValueError("Current arm differs from the frozen 3.7 episode")
        a = run_metrics(layout, current, None)
        b = run_metrics(layout, candidate_run, config)
        if a["order"] != b["order"]:
            raise ValueError("Candidate changed the selected route")
        gained, lost = not a["success"] and b["success"], a["success"] and not b["success"]
        cases.append(dict(raw_line=i, layout=layout, current=a, candidate=b,
                          gained=gained, lost=lost, extra_steps=b["steps"]-a["steps"]))
    total = dict(instances=len(cases), current=sum(r["current"]["success"] for r in cases),
                 candidate=sum(r["candidate"]["success"] for r in cases),
                 gained=sum(r["gained"] for r in cases), lost=sum(r["lost"] for r in cases),
                 extra_steps=sum(r["extra_steps"] for r in cases),
                 current_steps=sum(r["current"]["steps"] for r in cases),
                 candidate_steps=sum(r["candidate"]["steps"] for r in cases),
                 current_wall_seconds=sum(r["current"]["wall_seconds"] for r in cases),
                 candidate_wall_seconds=sum(r["candidate"]["wall_seconds"] for r in cases),
                 candidate_endings=dict(Counter(r["candidate"]["end_reason"] for r in cases)))
    passed = total["gained"] > 0 and total["lost"] == 0
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out/"cases.jsonl", cases)
    write_json(out/"verification.json", dict(schema="fetch-monitor-paired-grade-v1",
               split=manifest["split"], design_sha256=manifest["design_sha256"],
               candidate_sha256=digest(candidate), source=receipt,
               grader_sha256=digest(Path(__file__)), cases_sha256=digest(out/"cases.jsonl"),
               evidence_complete=True, total=total, tasks=summarize(cases, "candidate"),
               current_tasks=summarize(cases, "current"), passed=passed,
               rule="At least one baseline failure recovered and zero baseline successes lost"))
    print(manifest["split"], total, "passed", passed, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("protocol", "source", "candidate", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    grade(args.protocol, args.source, args.candidate, args.out)
