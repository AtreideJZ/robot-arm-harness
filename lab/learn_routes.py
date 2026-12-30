"""Distil a single optional route preference. Keep the complete ledger offline."""
import argparse
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from audit_online import read, records
from audit_planner import verify_dispatch
from audit_routes import digest
from demo import HERE, write_json, write_jsonl
from experience_data import A, B, frozen
from harness.experience import SCHEMA, Geometry, fingerprint, geometry, identifier, select_threshold, sweep


def outcome(r):
    result, events = r["result"], r["planning"]
    verify_dispatch(r, events)
    order = result["route"]["order"]
    lift, action = events[1], r["actions"][21]
    if (not order or lift["context"]["state"]["obs"]["step"] != 21
            or lift["context"]["check"]["verdict"] != "held" or action["target_id"] != order[0]
            or action["applied_action"] != r["trace"][22]["action"]
            or lift["decision"]["target"] != order[0] or lift["first_executed_step"] != 22
            or "withdrawal" in lift or "update" in lift["context"]):
        raise AssertionError("Missing physical evidence of a free or fixed reference choice")
    end = r["checks"][-1]
    return dict(order=order, planner=lift["planner_version"], attempt=lift["context"]["state"]["attempt_id"],
                request=lift["proposal"]["request_id"], decision_step=21, issued=lift["issued_version"],
                action_22=action["applied_action"], success=result["success"], reason=result["end_reason"],
                steps=result["steps"], stop=end["gate"]["reason"] if end["gate"] else None,
                stage=end["monitor"]["stage"], final_drift_m=end["monitor"]["drift_m"],
                peak_drift_m=max(c["monitor"]["drift_m"] or 0 for c in r["checks"][22:]),
                carry_xy_m=result["route"]["carry_xy_m"])


def pair_evidence(layout, free, other, line):
    if (free["actions"][:21] != other["actions"][:21] or free["trace"][:22] != other["trace"][:22]
            or free["planning"][1]["candidates"] != ["CarryTo(A)", "CarryTo(B)"]
            or free["planning"][1]["context"]["memory_refs"]
            or free["trace"][0]["block"][:2] != layout["reset_xy"]):
        raise AssertionError("Unpaired starts or non-free baseline")
    row = free["trace"][21]
    start, goal = row["block"][:2], row["goal"][:2]
    features = geometry(layout["task"], start, goal, A, B)
    a, b = outcome(free), outcome(other)
    if (a["planner"] != "global-xy-v1" or a["order"] != features.baseline
            or a["order"][::-1] != b["order"] or not b["planner"].startswith("fixed-order-")):
        raise AssertionError("Not a paired free choice and physical alternative")
    return dict(line=line, seed=layout["seed"], stratum=layout["stratum"],
                start_id=identifier(layout["reset_xy"]), lift_xy=start, goal_xy=goal,
                features=asdict(features), free=a, alternative=b)


def historical(out, splits):
    """Deduplicate prior outcomes. Only the unchanged branch was a free decision."""
    source = HERE/"results/phase3-2-3-runs/raw.jsonl.gz"
    manifest = read(source.parent/"receipt.json")
    if digest(source) != manifest["raw_sha256"]:
        raise ValueError("Previous archive changed")
    old, failures, votes = set(), [], set()
    for i, row in enumerate(records(source), 1):
        start = row["runs"]["unchanged"]["trace"][0]["block"][:2]
        sid = identifier(start)
        old.add(sid)
        for condition, r in row["runs"].items():
            if r["result"]["success"]:
                continue
            route = r["result"]["route"]["order"]
            other = row["runs"][route[0]+"_last"]
            eligible = condition == "unchanged" and other["result"]["success"]
            if eligible:
                votes.add(sid)
            failures.append(dict(line=i, seed=row["layout"]["seed"], planner=row["planner"],
                condition=condition, failed=route, alternative=other["result"]["route"]["order"],
                alternative_success=other["result"]["success"], free_choice_can_help=eligible,
                stop_step=r["result"]["steps"], reason=r["checks"][-1]["gate"]["reason"]))
    if old.intersection(x["start_id"] for split in splits.values() for x in split):
        raise ValueError("Historical start leaked into the new experiment")
    write_json(out/"history.json", dict(source_sha256=manifest["raw_sha256"], failures=failures,
               distinct_failed_layouts=len({x["seed"] for x in failures}),
               distinct_free_opportunities=len(votes), used_for_fit=0, prior_starts=len(old)))


def fit(protocol, train, out):
    splits, receipt = frozen(protocol), read(train/"receipt.json")
    raw = train/"raw.jsonl.gz"
    if (receipt["protocol_sha256"] != digest(protocol/"protocol.json")
            or receipt["raw_sha256"] != digest(raw) or receipt["pairs"] != len(splits["train"])):
        raise ValueError("Collection receipt mismatch")
    out.mkdir(parents=True, exist_ok=False)
    historical(out, splits)
    evidence = []
    for i, (layout, pair) in enumerate(zip(splits["train"], records(raw), strict=True), 1):
        if pair["layout"] != layout:
            raise ValueError("Out of split or reordered input")
        evidence.append(pair_evidence(layout, pair["free"], pair["alternative"], i))
    grid = sweep(evidence)
    selected = select_threshold(grid)
    for row in evidence:
        row["matched"] = bool(selected and Geometry(**row["features"]).matches(selected["threshold_mm"]))
    ledger = out/"evidence.jsonl"
    write_jsonl(ledger, evidence)
    card = dict(schema=SCHEMA, contract=fingerprint(), source=receipt, extractor_sha256=digest(Path(__file__)),
                purpose="rank two checkpoints at free lift only", source_log=raw.name,
                evidence_sha256=digest(ledger), grid=grid, selection=selected,
                status="candidate" if selected else "abstain", strata=Counter(r["stratum"] for r in evidence),
                baseline_failures=sum(not r["free"]["success"] for r in evidence))
    card["id"] = identifier(card)
    write_json(out/"candidate.json", card)
    print(card["status"], selected, "from", len(evidence), "starts", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("protocol", "train", "out"):
        p.add_argument("--"+flag, type=Path, required=True)
    args = p.parse_args()
    fit(args.protocol, args.train, args.out)
