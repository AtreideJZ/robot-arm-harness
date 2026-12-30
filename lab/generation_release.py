"""3.9 record the targeted-generator and final-candidate decision."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json
import json


def release(comparison, final, out):
    comparison_path = comparison
    comparison = read(comparison_path)
    final_grade = read(final/"verification.json") if final else None
    if final_grade is not None:
        # Only the frozen 3.9 comparison and its distinct held-out split are eligible.
        root = HERE/"results"
        targeted = root/"phase3-9-targeted-grade-v2"
        if (not comparison["passed"] or final_grade.get("split") != "final"
                or comparison["targeted_sha256"] != digest(targeted/"verification.json")
                or comparison["ordinary_sha256"] != digest(root/"phase3-8-validation-grade/verification.json")
                or digest(comparison_path) != digest(root/"phase3-9-comparison-v2/comparison.json")):
            raise ValueError("Unverified 3.9 comparison or wrong final split")
        seen = set()
        for split, folder in (("targeted", targeted), ("final", final)):
            grade = read(folder/"verification.json")
            design = root/f"phase3-9-{split}-design"/"design.json"
            layouts = read(design)["layouts"]
            starts = {x["start_id"] for x in layouts}
            rows = [json.loads(x) for x in (folder/"cases.jsonl").read_bytes().splitlines()]
            gained = sum(x["candidate"]["success"] and not x["current"]["success"] for x in rows)
            lost = sum(x["current"]["success"] and not x["candidate"]["success"] for x in rows)
            if (len(starts) != 80 or len(rows) != 80 or starts & (seen | set(read(design)["excluded"]))
                    or [x["layout"] for x in rows] != layouts or grade["split"] != split
                    or grade["design_sha256"] != digest(design) or not grade["evidence_complete"]
                    or grade["candidate_sha256"] != final_grade["candidate_sha256"]
                    or grade["rule_sha256"] != final_grade["rule_sha256"]
                    or grade["cases_sha256"] != digest(folder/"cases.jsonl")
                    or grade["total"]["gained"] != gained or grade["total"]["lost"] != lost
                    or grade["passed"] != (gained > 0 and lost == 0)):
                raise ValueError("Unbound 3.9 evidence")
            seen.update(starts)
    accepted = comparison["passed"] and final_grade is not None and final_grade["passed"]
    reasons = []
    if not comparison["passed"]:
        reasons.append("targeted_generation_or_candidate_gate")
    if final_grade is None:
        reasons.append("final_not_authorized")
    elif not final_grade["passed"]:
        reasons.append("final_no_gain_or_regression")
    out.mkdir(parents=True, exist_ok=False)
    files = dict(comparison=comparison_path)
    if final:
        files["final"] = final/"verification.json"
    write_json(out/"assessment.json", dict(schema="fetch-targeted-generation-release-v1",
               action="accept_candidate_opt_in" if accepted else "keep_original",
               accepted=accepted, reasons=reasons, stable="axes_2mm_opt_in" if accepted else "original",
               final_runs=80 if final_grade else 0,
               comparison=comparison["comparison"], final=final_grade["total"] if final_grade else None,
               evidence={name:digest(path) for name,path in files.items()},
               note="Opt-in acceptance does not change the default controller"))
    print("accepted" if accepted else "keep_original", reasons, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--final", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    release(args.comparison, args.final, args.out)
