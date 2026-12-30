"""Offline 3.4 selection. Never let a trial change the default planner or a prior bundle."""
import argparse
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
from statistics import median, mean
import subprocess
import sys

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json
from harness.experience import fingerprint, identifier, load_memory

BASE = "global-xy-v1/empty"
CONTROLS = ("empty", "neutral", "greedy")
RULE = dict(
    schema="route-release-v1", incumbent=BASE, challenger="global-xy-v1/route-preference-v1",
    trial="dev must beat empty and neutral to stage in isolation",
    release="holdout must beat empty, neutral and greedy; never lose an incumbent success",
    compare="more completions; if identical success sets, require median paired path saving above floor",
    minimum_saving_m=.001, require_actual_change_at=22, max_steps=80, max_free_requests=5,
    guard="same outcomes and motion under both visit_last constraints; no gate or budget violation",
    fallback="keep incumbent on ties, reject on regression; never automatically promote greedy")


def comparison(rows, control):
    won, lost, deltas = [], [], []
    for row in rows:
        a,b = row[control],row["candidate"]
        if a["success"] and b["success"]:
            diff = b["carry_xy_m"] - a["carry_xy_m"]
            if not isfinite(diff):
                raise ValueError("Nonfinite cost")
            deltas.append(diff)
        elif a["success"] != b["success"]:
            (won if b["success"] else lost).append(row["seed"])
    # Different success sets with equal counts cannot win by dropping expensive failures.
    wins = len(won) > len(lost) or (not won and not lost and bool(deltas)
                                     and median(deltas) < -RULE["minimum_saving_m"])
    return dict(wins=wins, recovered=won, lost=lost, shared=len(deltas),
                mean_delta_m=mean(deltas) if deltas else None,
                median_delta_m=median(deltas) if deltas else None)


def evaluate(rows, *, final, guards_ok=True):
    if not rows or len({r["seed"] for r in rows}) != len(rows):
        raise ValueError("Missing or duplicated cases")
    controls = CONTROLS if final else CONTROLS[:2]
    comparisons = {k:comparison(rows,k) for k in controls}
    reasons = []
    if not guards_ok:
        reasons.append("constraint_or_gate_regression")
    if any(r[k]["requests"] > RULE["max_free_requests"] or r[k]["steps"] > RULE["max_steps"]
           for r in rows for k in (*controls,"candidate")):
        reasons.append("budget_overrun")
    if any(r["candidate"]["first_difference"] != (RULE["require_actual_change_at"] if r["eligible"] else None)
           for r in rows) or not any(r["eligible"] for r in rows):
        reasons.append("missing_action_evidence")
    for k, c in comparisons.items():
        if k != "greedy" and c["lost"]:
            reasons.append("regressed_vs_"+k)
        if not c["wins"]:
            reasons.append("no_advantage_vs_"+k)
    return dict(passed=not reasons, reasons=reasons, comparisons=comparisons,
                success={k:sum(r[k]["success"] for r in rows) for k in (*controls,"candidate")})


def transitions(dev, final, version):
    """A staged version is only enabled in an isolated trial. Retain both snapshots."""
    if not dev["passed"]:
        return [dict(action="reject", before=BASE, after=BASE, reasons=dev["reasons"])]
    return [dict(action="stage", before=BASE, after=version, reasons=[]),
            dict(action="promote" if final["passed"] else "rollback", before=version,
                 after=version if final["passed"] else BASE, reasons=final["reasons"])]


def seal(path, body):
    if path.exists():
        raise FileExistsError(path)
    write_json(path, dict(**body, id=identifier(body)))


def verified(path):
    data = read(path)
    if data.pop("id") != identifier(data):
        raise ValueError("Changed version record")
    return data


def emit(out, candidate, dev, final, evidence):
    """Create a portable, immutable selection plus a copy of the exact candidate and ledger."""
    import shutil
    version = load_memory(candidate).memory_id
    events = transitions(dev, final, version)
    folder = out/"candidate"
    folder.mkdir(exist_ok=False)
    for file in ("candidate.json","evidence.jsonl"):
        shutil.copyfile(candidate/file, folder/file)
    if load_memory(folder).memory_id != version:
        raise ValueError("Candidate changed while publishing")
    seal(out/"base.json", dict(active=BASE, contract=fingerprint()))
    seal(out/"assessment.json", dict(rule=RULE, dev=dev, holdout=final, evidence=evidence,
                                     version=version, events=events))
    seal(out/"release.json", dict(created=datetime.now().astimezone().isoformat(),
         assessment_sha256=digest(out/"assessment.json"), base_sha256=digest(out/"base.json"),
         active=events[-1]["after"], action=events[-1]["action"]))


def resolve(folder):
    """Check local integrity, including the selected version and its paired outcome ledger."""
    entry = verified(folder/"release.json")
    if (entry["assessment_sha256"] != digest(folder/"assessment.json")
            or entry["base_sha256"] != digest(folder/"base.json")
            or verified(folder/"base.json") != dict(active=BASE, contract=fingerprint())):
        raise ValueError("Changed decision inputs or runtime")
    assessment = verified(folder/"assessment.json")
    for name in ("cases.jsonl","guards.jsonl","verification.json"):
        if digest(folder/name) != assessment["evidence"][name]:
            raise ValueError("Changed release evidence")
    rows = list(map(json.loads,(folder/"cases.jsonl").read_bytes().splitlines()))
    guards = list(map(json.loads,(folder/"guards.jsonl").read_bytes().splitlines()))
    audit = read(folder/"verification.json")
    if not rows or not guards or len(rows)!=audit["layouts"] or 2*len(guards)!=audit["hard_runs"]:
        raise ValueError("Incomplete release evidence")
    ok = all(r[k]["compliant"] for r in guards for k in ("empty","candidate"))
    if evaluate(rows,final=True,guards_ok=ok)!=assessment["holdout"]:
        raise ValueError("Selection does not reproduce")
    trial = folder/"candidate"
    version = load_memory(trial).memory_id
    events = transitions(assessment["dev"], assessment["holdout"], version)
    if (assessment["rule"] != RULE or assessment["version"] != version or assessment["events"] != events
            or events[-1]["after"] != entry["active"] or events[-1]["action"] != entry["action"]):
        raise ValueError("Inconsistent selection")
    return trial if entry["active"] != BASE else None


def main():
    cli = argparse.ArgumentParser(description="Run a sealed local selection via the unchanged demo.")
    cli.add_argument("--release", type=Path, required=True)
    cli.add_argument("--task", choices=("place","hold"), required=True)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--goal-xy", nargs=2, type=float)
    cli.add_argument("--visit-last", choices=("A","B"))
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    trial = resolve(args.release)
    out = args.out or HERE/"results"/datetime.now().strftime("release_%Y%m%d_%H%M%S_%f")
    cmd = [sys.executable,"-B","-X","utf8",str(HERE/"demo.py"),"--engine","scheduler","--enforce",
           "--planner","global","--max-steps","80","--task",args.task,"--seed",str(args.seed),"--out",str(out)]
    if trial:
        cmd.extend(["--route-memory",str(trial)])
    if args.goal_xy:
        cmd.extend(["--goal-xy",*map(str,args.goal_xy)])
    if args.visit_last:
        cmd.extend(["--visit-last",args.visit_last])
    selection = read(args.release/"release.json")
    print(selection["action"], selection["active"], flush=True)
    if out.exists():
        cli.error("New output folder required")
    result = subprocess.run(cmd)
    if result.returncode in (0,1) and (out/"summary.json").is_file():
        write_json(out/"release.json",selection)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
