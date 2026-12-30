"""3.8 build a capability profile and select an improvement target from train evidence only."""
import argparse
import json
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json

TRAIN = HERE/"results/phase3-7-grade"
FOLLOW = HERE/"results/phase3-7-followup"
RECOUNT = HERE/"results/phase3-7-audit"


def build():
    verification = read(TRAIN/"verification.json")
    cases = [json.loads(s) for s in (TRAIN/"cases.jsonl").read_text(encoding="utf-8").splitlines()]
    follow = read(FOLLOW/"verification.json")
    recount = read(RECOUNT/"recount.json")
    if (digest(TRAIN/"cases.jsonl") != verification["cases_sha256"]
            or digest(TRAIN/"verification.json") != follow["grade_sha256"]
            or len(cases) != 80 or follow["blocked"] != 4):
        raise ValueError("Changed or incomplete train evidence")
    dimensions = dict(
        route_selection=dict(total=48, compliant=sum(r["checkpoint_compliant"] for r in cases
                                                      if r["revision_kind"] == "free")),
        precedence=dict(total=32, compliant=sum(r["visit_last_compliant"] is True for r in cases)),
        carrying=dict(total=80, compliant=sum(r["carried_in_air"] for r in cases)),
        terminal=dict(total=80, successful=sum(r["success"] for r in cases)),
        lower_gate=dict(total=80, possible_slip_stops=sum(r["gate_reason"] == "possible_slip"
                                                            for r in cases)))
    clusters = []
    for reason in sorted({r["gate_reason"] for r in cases if not r["success"]}):
        failed = [r for r in cases if not r["success"] and r["gate_reason"] == reason]
        tasks = {r["key"] for r in failed}
        mixed = {key for key in tasks if 0 < verification["tasks"][key]["successes"] < 8}
        diagnostic = [r for r in follow["reports"] if r["seed"] in {x["seed"] for x in failed}]
        eligible = (len(failed) >= 2 and mixed == tasks and len(diagnostic) == len(failed)
                    and all(r["checkpoint_compliant"] and r["carried_in_air"] for r in failed)
                    and all(r["diagnostic_success"] and r["contact_before_open"] for r in diagnostic)
                    and dimensions["route_selection"]["compliant"] == 48
                    and dimensions["precedence"]["compliant"] == 32)
        clusters.append(dict(component="lower_monitor" if reason == "possible_slip" else "unmapped",
                             reason=reason, failures=len(failed), tasks=sorted(tasks),
                             mixed_tasks=sorted(mixed), seeds=[r["seed"] for r in failed],
                             independent_followup_success=len(diagnostic), eligible=eligible))
    eligible = [c for c in clusters if c["eligible"] and c["component"] == "lower_monitor"]
    if len(eligible) != 1:
        raise ValueError("Expected exactly one evidence-backed monitor target or abstain")
    selected = eligible[0]
    hypothesis = dict(
        statement="Nominal lowering can accumulate X-dominant relative motion across the 10 mm norm "
                  "warning; directional and aperture cues may reduce false stops without weakening loss detection.",
        selected_component="lower_monitor",
        selection_rule="At least two failures, every failed task mixed, all checkpoints and carrying compliant, "
                       "all stops recovered in isolated follow-up, and no route or precedence failures.",
        allowed_changes=["lower_monitor"], excluded_changes=["planner", "skills", "release_alignment", "route_memory"],
        falsifiers=["Any original training success becomes a failure",
                    "Any secure development branch is falsely stopped",
                    "Any originally timely loss becomes late or missed",
                    "No reduction in common-window late or missed losses",
                    "Any validation regression or no validation gain",
                    "Any final-test regression or no final-test gain"],
        evidence_pairs=recount["mixed_pairs"])
    profile = dict(schema="fetch-capability-profile-v1", source=dict(
                       grade=digest(TRAIN/"verification.json"), cases=digest(TRAIN/"cases.jsonl"),
                       followup=digest(FOLLOW/"verification.json"), recount=digest(RECOUNT/"recount.json")),
                   evidence_scope="3.7 train and its isolated follow-up only; no validation or final-test outcomes",
                   dimensions=dimensions, failure_clusters=clusters, selected=selected,
                   hypothesis=hypothesis)
    decision = dict(schema="fetch-improvement-decision-v1", source_profile_sha256=None,
                    selected_component="lower_monitor", action="evaluate_declared_monitor_candidates",
                    reason=selected, hypothesis=hypothesis)
    return profile, decision


def emit(out):
    profile, decision = build()
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"profile.json", profile)
    decision["source_profile_sha256"] = digest(out/"profile.json")
    write_json(out/"decision.json", decision)
    print(json.dumps(dict(dimensions=profile["dimensions"], selected=profile["selected"]), indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    emit(parser.parse_args().out)
