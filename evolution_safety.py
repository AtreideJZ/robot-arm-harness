"""3.8 evaluate the selected monitor on the separate 3.5.1 safety starts."""
import argparse
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from demo import HERE, write_json
from evolution_select import development_metrics, spec
from grade_cadence import sealed
from grade_holdout import public
from grade_lower import validate_branch
from lower_shadow import MODES
from lower_trials import fixtures

PROTOCOL = HERE/"results/phase3-5-1-design"
SOURCE = HERE/"results/phase3-5-1-runs"


def safety_rows():
    layouts, receipt = sealed(PROTOCOL, SOURCE)
    rows = []
    for layout, record in zip(layouts, records(SOURCE/"raw.jsonl.gz"), strict=True):
        active, branches = record["active"], record["branches"]
        if layout != record["layout"] or list(branches) != [f["name"] for f in fixtures()]:
            raise ValueError("Changed safety-validation matrix")
        task_spec = spec(layout, active["trace"])
        for fixture in fixtures():
            branch = branches[fixture["name"]]
            base = validate_branch(layout, active, fixture, branch, branches["clean"])
            trace = active["trace"][:61]+branch["trace"]
            rows.append(dict(seed=layout["seed"], kind=fixture["kind"], start=fixture["start"],
                             truth=base["truth"], current=base["current"],
                             common=base["truth"]["label"] == "loss" and not any(
                                 base[k]["prior"] for k in MODES),
                             spec=task_spec,
                             samples=tuple((r["stage"], public(r)) for r in trace[:67])))
    if len(rows) != receipt["branches"]:
        raise ValueError("Incomplete safety-validation archive")
    return rows


def evaluate(candidate, out):
    card = read(candidate)
    config = card["selected"]["config"]
    metrics = development_metrics(config, safety_rows())
    passed = (metrics["secure_false_stop"] == 0 and metrics["newly_late"] == 0
              and metrics["candidate_late_missed"] < metrics["current_late_missed"])
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"verification.json", dict(schema="fetch-monitor-safety-validation-v1",
               candidate_sha256=digest(candidate), source_grade_sha256=digest(
                   HERE/"results/phase3-5-1-grade/verification.json"),
               script_sha256=digest(Path(__file__)), metrics=metrics, passed=passed,
               rule="Zero secure false stops, zero originally timely loss newly late/missed, "
                    "and strictly fewer common late/missed"))
    print("Safety validation", metrics, "passed", passed, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.candidate, args.out)
