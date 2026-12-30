"""3.9 v2: recompute mixed-cell labels using each cell's actual instance count."""
import argparse
from collections import Counter
import json
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import write_json
from generation_suite import ARMS, GROUPS


def revise(grade, out):
    verification = read(grade/"verification.json")
    source = grade/"cases.jsonl"
    cases = [json.loads(s) for s in source.read_text(encoding="utf-8").splitlines()]
    if len(cases) != 80 or digest(source) != verification["cases_sha256"]:
        raise ValueError("Changed or incomplete case archive")
    cells = {}
    for order, band in GROUPS:
        for branch in ARMS:
            rows = [r for r in cases if r["layout"]["key"] == f"{order}_{band}"
                    and r["layout"]["arm"] == branch]
            cell = dict(instances=len(rows), current=sum(r["current"]["success"] for r in rows),
                        candidate=sum(r["candidate"]["success"] for r in rows),
                        gained=sum(r["gained"] for r in rows), lost=sum(r["lost"] for r in rows),
                        extra_steps=sum(r["extra_steps"] for r in rows),
                        candidate_endings=dict(Counter(r["candidate"]["end_reason"] for r in rows)))
            cell["mixed_baseline"] = 0 < cell["current"] < len(rows)
            cells[f"{order}_{band}/{branch}"] = cell
    discrimination = dict(baseline_failures=80-verification["total"]["current"],
                          mixed_cells=sum(c["mixed_baseline"] for c in cells.values()),
                          cells_with_gain=sum(c["gained"] > 0 for c in cells.values()),
                          cells_with_loss=sum(c["lost"] > 0 for c in cells.values()))
    out.mkdir(parents=True, exist_ok=False)
    (out/"cases.jsonl").write_bytes(source.read_bytes())
    revised = dict(verification, cells=cells, discrimination=discrimination,
                   previous_grade_sha256=digest(grade/"verification.json"),
                   grader_sha256=digest(Path(__file__)),
                   metric_fix="mixed_baseline uses 0 < current < actual cell instance count")
    write_json(out/"verification.json", revised)
    print(verification["split"], discrimination, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grade", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    revise(args.grade, args.out)
