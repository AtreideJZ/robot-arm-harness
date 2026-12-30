"""3.9 grade targeted pairs and measure how much discriminative evidence they provide."""
import argparse
from collections import Counter
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from demo import write_json, write_jsonl
from evolution_grade import run_metrics, summarize
from generation_suite import ARMS, GROUPS, frozen


def grade(protocol, source, candidate, out):
    rule = protocol/"rule.json"
    layouts = frozen(protocol, rule, candidate)
    manifest = read(source/"manifest.json")
    receipt = read(source/"receipt.json")
    raw = source/"raw.jsonl.gz"
    card = read(candidate)
    if (receipt["manifest_sha256"] != digest(source/"manifest.json")
            or receipt["raw_sha256"] != digest(raw) or manifest["layouts"] != layouts
            or manifest["candidate_sha256"] != digest(candidate)
            or manifest["config"] != card["selected"]["config"] or receipt["runs"] != 160):
        raise ValueError("Changed targeted batch or candidate")
    cases = []
    for i, (layout, row) in enumerate(zip(layouts, records(raw), strict=True), 1):
        if row["layout"] != layout or set(row["runs"]) != {"current", "candidate"}:
            raise ValueError("Changed or incomplete targeted pair")
        current, candidate_run = row["runs"]["current"], row["runs"]["candidate"]
        if current["trace"][:61] != candidate_run["trace"][:61] \
                or current["actions"][:60] != candidate_run["actions"][:60]:
            raise ValueError("Candidate changed the prefix before lowering")
        a = run_metrics(layout, current, None)
        b = run_metrics(layout, candidate_run, card["selected"]["config"])
        gained, lost = not a["success"] and b["success"], a["success"] and not b["success"]
        cases.append(dict(raw_line=i, layout=layout, current=a, candidate=b,
                          gained=gained, lost=lost, extra_steps=b["steps"]-a["steps"]))
    def totals(rows):
        return dict(instances=len(rows), current=sum(r["current"]["success"] for r in rows),
                    candidate=sum(r["candidate"]["success"] for r in rows),
                    gained=sum(r["gained"] for r in rows), lost=sum(r["lost"] for r in rows),
                    extra_steps=sum(r["extra_steps"] for r in rows),
                    candidate_endings=dict(Counter(r["candidate"]["end_reason"] for r in rows)))
    total = totals(cases)
    total.update(current_steps=sum(r["current"]["steps"] for r in cases),
                 candidate_steps=sum(r["candidate"]["steps"] for r in cases),
                 current_wall_seconds=sum(r["current"]["wall_seconds"] for r in cases),
                 candidate_wall_seconds=sum(r["candidate"]["wall_seconds"] for r in cases))
    cells = {}
    for order, band in GROUPS:
        for branch in ARMS:
            rows = [r for r in cases if r["layout"]["key"] == f"{order}_{band}"
                    and r["layout"]["arm"] == branch]
            cell = totals(rows)
            cell["mixed_baseline"] = 0 < cell["current"] < 10
            cells[f"{order}_{band}/{branch}"] = cell
    discrimination = dict(baseline_failures=80-total["current"],
                          mixed_cells=sum(c["mixed_baseline"] for c in cells.values()),
                          cells_with_gain=sum(c["gained"] > 0 for c in cells.values()),
                          cells_with_loss=sum(c["lost"] > 0 for c in cells.values()))
    passed = total["gained"] > 0 and total["lost"] == 0
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out/"cases.jsonl", cases)
    write_json(out/"verification.json", dict(schema="fetch-targeted-task-grade-v1",
               split=manifest["split"], design_sha256=manifest["design_sha256"],
               rule_sha256=manifest["rule_sha256"], candidate_sha256=digest(candidate),
               source=receipt, grader_sha256=digest(Path(__file__)),
               cases_sha256=digest(out/"cases.jsonl"), evidence_complete=True,
               total=total, cells=cells, discrimination=discrimination,
               tasks=summarize(cases, "candidate"), current_tasks=summarize(cases, "current"),
               passed=passed, rule="At least one baseline failure recovered and zero successes lost"))
    print(manifest["split"], total, discrimination, "passed", passed, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("protocol", "source", "candidate", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    grade(args.protocol, args.source, args.candidate, args.out)
