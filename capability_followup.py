"""3.7 isolated follow-up for gate-stopped Place episodes; never changes formal scores."""
import argparse
import gzip
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from capability_baseline import frozen
from demo import write_json
from diagnose_stops import follow


def is_stop(row):
    return row["run"]["result"]["end_reason"] == "gate_blocked"


def diagnose(protocol, source, grade, out):
    frozen(protocol)
    receipt = read(source/"receipt.json")
    verification = read(grade/"verification.json")
    raw = source/"raw.jsonl.gz"
    if (receipt["raw_sha256"] != digest(raw) or verification["source"] != receipt
            or digest(grade/"cases.jsonl") != verification["cases_sha256"]):
        raise ValueError("Changed or inconsistent formal evidence")
    out.mkdir(parents=True, exist_ok=False)
    log = out/"diagnostic.jsonl.gz"
    reports = []
    with gzip.open(log, "xt", encoding="utf-8", compresslevel=3) as stream:
        for row in records(raw):
            if not is_stop(row):
                continue
            branch = follow(row["layout"], row["run"])
            reports.append(branch["summary"])
            stream.write(json.dumps(branch, allow_nan=False)+"\n")
    if len(reports) != sum(v["possible_slip_stops"] for v in verification["tasks"].values()):
        raise ValueError("A gate stop is missing or outside the established follow-up scope")
    write_json(out/"verification.json", dict(schema="fetch-capability-followup-v1",
               design_sha256=digest(protocol/"design.json"), raw_sha256=digest(raw),
               grade_sha256=digest(grade/"verification.json"), script_sha256=digest(Path(__file__)),
               diagnostic_sha256=digest(log), scope="Separate counterfactual follow-up; formal scores unchanged.",
               blocked=len(reports), diagnostic_success=sum(r["diagnostic_success"] for r in reports),
               continuous_two_finger_lower=sum(r["contact_before_open"] for r in reports),
               reports=reports))
    print("Follow-up", len(reports), "stops;", sum(r["diagnostic_success"] for r in reports),
          "completed in isolated simulations", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("protocol", "source", "grade", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    diagnose(args.protocol, args.source, args.grade, args.out)
