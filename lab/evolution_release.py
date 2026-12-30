"""3.8 record the pre-registered version decision without changing the stable controller."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import write_json


def decide(train, safety, validation, final=None):
    gates = dict(train=train["passed"] and train["total"]["gained"] > 0
                 and train["total"]["lost"] == 0,
                 safety=safety["passed"],
                 validation=validation["passed"])
    if final is not None:
        gates["final"] = final["passed"]
    passed = all(gates.values()) and "final" in gates
    reasons = [] if passed else [name for name, value in gates.items() if not value]
    if "final" not in gates:
        reasons.append("final_not_authorized")
    return dict(action="accept_candidate_opt_in" if passed else "keep_original",
                accepted=passed, gates=gates, reasons=reasons,
                final_runs=final["total"]["instances"] if final is not None else 0,
                stable="original" if not passed else "axes_2mm_opt_in")


def release(candidate, train, safety, validation, final, out):
    card = read(candidate)
    train_grade = read(train/"verification.json")
    safety_grade = read(safety/"verification.json")
    validation_grade = read(validation/"verification.json")
    final_grade = read(final/"verification.json") if final else None
    if (train_grade["candidate_sha256"] != digest(candidate)
            or safety_grade["candidate_sha256"] != digest(candidate)
            or validation_grade["candidate_sha256"] != digest(candidate)
            or card["status"] != "selected"):
        raise ValueError("Version or candidate mismatch")
    if final_grade and final_grade["candidate_sha256"] != digest(candidate):
        raise ValueError("Final candidate mismatch")
    decision = decide(train_grade, safety_grade, validation_grade, final_grade)
    files = dict(candidate=candidate, train=train/"verification.json",
                 safety=safety/"verification.json", validation=validation/"verification.json")
    if final:
        files["final"] = final/"verification.json"
    evidence = {name:digest(path) for name,path in files.items()}
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"assessment.json", dict(schema="fetch-monitor-release-v1",
               candidate=card["selected"]["name"], decision=decision, evidence=evidence,
               totals=dict(train=train_grade["total"], safety=safety_grade["metrics"],
                           validation=validation_grade["total"],
                           final=final_grade["total"] if final_grade else None),
               note="An opt-in acceptance would still require an explicit deployment step; "
                    "this run never changes the default controller."))
    print(decision, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("candidate", "train", "safety", "validation", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--final", type=Path)
    args = parser.parse_args()
    release(args.candidate, args.train, args.safety, args.validation, args.final, args.out)
