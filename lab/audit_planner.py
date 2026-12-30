"""Check competing proposals on one prefix, then replay the frozen 2.4 CPU batch."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys

import arm
from audit_intervention import run, stationary_probe
from demo import HERE, write_json, write_jsonl
from harness.dispatch import Planning
from harness.planner import RulePlanner

SOURCE = HERE / "results/phase2-4-sweep/raw.jsonl.gz"


class AtLift:
    """Test double. Override only the skill after a successful lift."""
    version = "probe-v1"

    def __init__(self, *proposal):
        self.proposal = proposal

    def propose(self, ctx):
        if ctx.state.completed == "Pick" and ctx.check.verdict == "held":
            return ctx.propose(*self.proposal)
        return RulePlanner().propose(ctx)


def boundary(out):
    variants = [
        (("Carry", "goal", "Place"), None),
        (("Place", "goal"), "carry_required"),
        (("Pick", "block", "Carry", "Place"), "already_held"),
        (("lower", "goal"), "stage_not_skill"),
        (("release", "goal"), "stage_not_skill"),
        (("Carry", "other", "Place"), "invalid_target"),
    ]
    samples, logs = [], []
    for proposal, expected in variants:
        plan = Planning(AtLift(*proposal))
        record = run("place", arm.SEEDS["place"], enforce=True, planning=plan)
        event = plan.events[1]
        context = event["context"].copy()
        context.pop("request_id")  # scoped to a single call, including across episodes
        if expected is None:
            reference, shared = record, context
            if (not record["result"]["success"] or event["first_executed_step"] != 22
                    or record["actions"][21]["stage"] != "carry"):
                raise AssertionError("Missing approved Carry")
        elif (len(record["actions"]) != 21 or record["result"]["steps"] != 21
              or event["first_executed_step"] is not None or event["issued_version"] is not None
              or record["result"]["end_reason"] != expected):
            raise AssertionError(f"Unexpected dispatch for {proposal}")
        if (context != shared or context["check"]["verdict"] != "held"
                or record["trace"][:22] != reference["trace"][:22]
                or record["actions"][:21] != reference["actions"][:21]
                or event["rejection"] != expected):
            raise AssertionError("The two branches must agree right up to the proposal")
        samples.append(dict(proposal=proposal, rejection=event["rejection"],
                            issued_version=event["issued_version"],
                            action_22=next(iter(record["actions"][21:22]), None),
                            total_actions=len(record["actions"]), final_step=record["result"]["steps"]))
        logs.append(dict(events=plan.events, **record))
    write_json(out/"boundary.json", dict(task="place", seed=arm.SEEDS["place"],
               shared_context_except_request_id=shared, identical_prefix_steps=21,
               first_proposal_difference_at=21, first_action_difference_at=22, branches=samples))
    with gzip.open(out/"boundary.jsonl.gz", "xt", encoding="utf-8") as raw:
        for item in logs:
            raw.write(json.dumps(item, allow_nan=False) + "\n")
    print("Verified Carry at 22 and five refusals at 21", flush=True)


def verify_dispatch(record, events):
    """Every action must belong to exactly one signed skill, with no gaps or overlap."""
    cursor, version_id = 0, 0
    for event in events:
        source = event["context"]
        if (source["state"]["obs"]["step"] != cursor or source["plan_version"] != version_id
                or event["fallback"]):
            raise AssertionError("Request did not use the current observation and plan")
        if event["decision"]["skill"] is None:
            if (event["issued_version"] is not None or event["first_executed_step"] is not None
                    or event["last_executed_step"] is not None):
                raise AssertionError("A denied or stopped plan advanced")
            continue
        version_id += 1
        last = event["last_executed_step"]
        if "withdrawal" in event:
            withdrawal = event["withdrawal"]
            if (event["decision"]["skill"] != "CarryTo" or event["rejection"]
                    or event["issued_version"] != version_id or event["first_executed_step"] is not None
                    or last is not None or event["first_stage"] is not None or withdrawal["step"] != cursor
                    or withdrawal["intent"]["plan_version"] != version_id
                    or withdrawal["gate"] != {"allow": False, "reason": "stale_plan"}):
                raise AssertionError("Withdrawn version was not blocked before execution")
            continue
        if (event["rejection"] or event["issued_version"] != version_id
                or event["first_executed_step"] != cursor + 1 or last <= cursor
                or record["actions"][cursor]["stage"] != event["first_stage"]
                or any(c["intent"]["plan_version"] != version_id
                       for c in record["checks"][cursor:last])):
            raise AssertionError("Invalid skill to action linkage")
        cursor = last
    if cursor != len(record["actions"]):
        raise AssertionError("Unaccounted action")


def compare_logs(case, arm_id, old, new, events):
    if any(old[k] != new[k] for k in ("trace", "actions", "result")):
        raise AssertionError(f"Physical or score difference in {case} {arm_id}")
    if old["checks"] == new["checks"] and old["decisions"] == new["decisions"]:
        return None
    # Pulse on the final carry step: the same denial moves before skill construction.
    before, after = old["checks"][-1], new["checks"][-1]
    if (case["pulse"] != 34 or arm_id != "b"
            or old["checks"][:-1] != new["checks"][:-1]
            or old["decisions"][:-2] != new["decisions"][:-1]
            or before["monitor"] != after["monitor"] or before["gate"]["allow"]
            or events[-1]["rejection"] != before["gate"]["reason"]
            or old["decisions"][-1]["rejected_step"] != 35
            or new["decisions"][-1]["reason"] != "gate_blocked"
            or after["intent"] is not None or after["executed_step"] is not None):
        raise AssertionError(f"Unexplained control difference in {case} {arm_id}")
    return dict(env_step=34, old_stage=before["intent"]["stage"],
                new_rejected_skill=events[-1]["proposal"]["skill"],
                reason=events[-1]["rejection"], suppressed_step=35)


def sweep(out):
    rows, counts, reasons, seen = [], Counter(), Counter(), set()
    with gzip.open(SOURCE, "rt", encoding="utf-8") as raw, \
            gzip.open(out/"planning.jsonl.gz", "xt", encoding="utf-8") as log:
        for line in raw:
            archive = json.loads(line)
            case = archive["case"]
            identity = {k: case[k] for k in ("task", "seed", "mode", "budget", "pulse", "miss")}
            key = tuple(identity.values())
            if key in seen:
                raise AssertionError("Repeated case")
            seen.add(key)
            for side in ("a", "b"):
                # The 196 shadow controls intentionally continue after a denial.
                active = side == "b" or case["mode"] == "retry"
                planning = Planning(RulePlanner()) if active else None
                new = run(case["task"], case["seed"], enforce=active, planning=planning,
                          max_steps=case["budget"], miss=case["miss"], drop_step=case["pulse"],
                          retry_once=side == "b" and case["mode"] == "retry")
                events = planning.events if active else []
                if active:
                    verify_dispatch(new, events)
                    log.write(json.dumps(dict(**identity, side=side, events=events),
                                         allow_nan=False) + "\n")
                    counts["planning_requests"] += len(events)
                    reasons.update(e["rejection"] for e in events if e["rejection"])
                # Normalize tuple fields in decision records to the archive's JSON arrays.
                new["decisions"] = json.loads(json.dumps(new["decisions"], allow_nan=False))
                diff = compare_logs(case, side, archive[side], new, events)
                counts["earlier_admission_denials" if diff else "unchanged_control_logs"] += 1
                counts["planner_runs" if active else "original_shadow_runs"] += 1
                counts["matched_runs"] += 1
                counts["matched_actions"] += len(new["actions"])
                rows.append(dict(**identity, side=side, planner=active, steps=len(new["actions"]),
                                 end_reason=new["result"]["end_reason"], success=new["result"]["success"],
                                 trace_actions_result_equal=True, control_difference=diff))
            if case["pulse"] is not None:
                tail = stationary_probe(case["task"], case["seed"], new["trace"], case["a_steps"])
                if tail != archive["stationary_tail"]:
                    raise AssertionError(f"Stationary follow-up mismatch in {case}")
                counts["matched_separate_tails"] += 1
            if len(seen) % 18 == 0:
                print(f"{len(seen)} pairs checked", flush=True)
    if (len(seen), counts["planner_runs"], counts["original_shadow_runs"],
            counts["matched_separate_tails"], counts["earlier_admission_denials"]) != (252, 308, 196, 182, 14):
        raise AssertionError("Incomplete phase 2.4 regression")
    write_jsonl(out/"cases.jsonl", rows)
    summary = dict(pairs=len(seen), **counts, admission_reasons=dict(reasons),
                   comparison=["trace", "actions", "result"], physical_or_score_mismatches=0)
    write_json(out/"verification.json", summary)
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--boundary-only", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    sources = [Path(__file__).resolve(), HERE/"audit_intervention.py", HERE/"arm.py",
               HERE/"demo.py", HERE/"uv.lock", *sorted((HERE/"harness").glob("*.py"))]
    if not args.boundary_only:
        sources.append(SOURCE)
    write_json(args.out/"manifest.json", dict(
        start=datetime.now().astimezone().isoformat(), cli=sys.argv[1:], env=arm.ENV_ID,
        python=sys.version.split()[0], planner=RulePlanner.version,
        versions={k: version(k) for k in ("gymnasium", "gymnasium-robotics", "mujoco", "numpy")},
        sha256={p.relative_to(HERE).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sources}))
    boundary(args.out)
    if not args.boundary_only:
        sweep(args.out)


if __name__ == "__main__":
    main()
