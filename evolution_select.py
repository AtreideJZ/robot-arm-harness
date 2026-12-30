"""3.8 select one lower-monitor candidate from train and development safety evidence only."""
import argparse
from collections import Counter
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from demo import HERE, write_json
from evolution_monitor import configs, name, observe_lower
from grade_holdout import public
from grade_lower import sealed, timing, validate_branch
from harness.checkpoints import OnlineCheckpointTask
from harness.contracts import TaskSpec
from lower_shadow import MODES
from lower_trials import fixtures

TRAIN = HERE/"results/phase3-7-runs"
GRADE = HERE/"results/phase3-7-grade"
FOLLOW = HERE/"results/phase3-7-followup"
DEV = HERE/"results/phase3-5-design"
DEV_RUNS = HERE/"results/phase3-5-runs"


def spec(layout, trace):
    return OnlineCheckpointTask.from_task(TaskSpec(layout["task"], tuple(layout["goal_xyz"]),
                                                   trace[0]["block"][2], 80))


def train_rows():
    receipt = read(TRAIN/"receipt.json")
    follow_verification = read(FOLLOW/"verification.json")
    if (receipt["raw_sha256"] != digest(TRAIN/"raw.jsonl.gz")
            or follow_verification["raw_sha256"] != receipt["raw_sha256"]
            or follow_verification["blocked"] != 4):
        raise ValueError("Changed training archive or follow-up")
    follow = {r["summary"]["seed"]:r for r in records(FOLLOW/"diagnostic.jsonl.gz")}
    return list(records(TRAIN/"raw.jsonl.gz")), follow


def train_metrics(config, rows, follow):
    current = candidate = 0
    gains, losses, stopped = [], [], []
    for row in rows:
        layout, run = row["layout"], row["run"]
        original = run["result"]["success"]
        if layout["task"] == "hold":
            passed = original
        else:
            replacement = follow.get(layout["seed"])
            trace = replacement["trace"] if replacement else run["trace"]
            if len(trace) < 67:
                raise ValueError("Missing public lower window")
            events = observe_lower(((r["stage"], public(r)) for r in trace[:67]),
                                   spec(layout, trace), config)
            original_stop = run["result"]["end_reason"] == "gate_blocked"
            if original_stop and events.get("current", {}).get("step") != run["result"]["steps"]:
                raise ValueError("Original stop did not reproduce")
            passed = not events.get("candidate") and (
                original or bool(replacement and replacement["summary"]["diagnostic_success"]))
            if events.get("candidate"):
                stopped.append(dict(seed=layout["seed"], **events["candidate"]))
        current += original
        candidate += passed
        if passed and not original:
            gains.append(layout["seed"])
        if original and not passed:
            losses.append(layout["seed"])
    return dict(current=current, candidate=candidate, gains=gains, losses=losses,
                candidate_stops=stopped)


def development_rows():
    layouts, receipt = sealed(DEV, DEV_RUNS)
    rows = []
    for layout, record in zip(layouts, records(DEV_RUNS/"raw.jsonl.gz"), strict=True):
        active, branches = record["active"], record["branches"]
        if layout != record["layout"] or list(branches) != [f["name"] for f in fixtures()]:
            raise ValueError("Changed development matrix")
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
        raise ValueError("Incomplete development archive")
    return rows


def development_metrics(config, rows):
    secure_false = common_late = current_late = newly_late = newly_timely = all_late = 0
    statuses = Counter()
    for row in rows:
        events = observe_lower(row["samples"], row["spec"], config)
        current = row["current"]
        if events.get("current", {}).get("step") != current["alarm"] \
                or events.get("current", {}).get("reason") != current["reason"]:
            raise ValueError("Current observer differs from frozen development replay")
        result = timing(events.get("candidate"), row["truth"], row["start"])
        statuses[result["status"]] += 1
        if row["truth"]["label"] == "secure":
            secure_false += result["status"] == "false_stop"
        if row["truth"]["label"] == "loss":
            all_late += result["status"] in ("late", "miss")
        if row["common"]:
            late = result["status"] in ("late", "miss")
            common_late += late
            current_late += current["status"] in ("late", "miss")
            newly_late += current["status"] == "timely" and late
            newly_timely += current["status"] != "timely" and result["status"] == "timely"
    return dict(rows=len(rows), statuses=dict(statuses), secure_false_stop=secure_false,
                common_n=sum(r["common"] for r in rows), current_late_missed=current_late,
                candidate_late_missed=common_late, newly_late=newly_late,
                newly_timely=newly_timely, all_loss_late_missed=all_late)


def eligible(train, development):
    return (train["candidate"] == 80 and not train["losses"] and len(train["gains"]) == 4
            and development["secure_false_stop"] == 0 and development["newly_late"] == 0
            and development["candidate_late_missed"] < development["current_late_missed"])


def select(out):
    rows, follow = train_rows()
    development = development_rows()
    evaluations = []
    for config in configs():
        train = train_metrics(config, rows, follow)
        safety = development_metrics(config, development)
        evaluations.append(dict(config=config, name=name(config), train=train, development=safety,
                                eligible=eligible(train, safety)))
    candidates = [r for r in evaluations if r["eligible"]]
    candidates.sort(key=lambda r:(r["development"]["candidate_late_missed"],
                                  -r["development"]["newly_timely"],
                                  -(r["config"]["aperture_m"] or 0)))
    selected = candidates[0] if candidates else None
    rule = dict(train="80/80 counterfactual completions, four gains and zero losses",
                secure="zero false stops on secure development branches",
                loss="zero originally timely losses becoming late/missed; strictly fewer common late/missed",
                rank="fewest common late/missed, most newly timely, then larger aperture threshold",
                validation="Paired normal validation gain with zero losses; separate safety validation uses the same zero-regression rule",
                final="One paired final-test gain with zero losses; otherwise keep the original active monitor")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"evaluation.json", dict(schema="fetch-monitor-candidate-grid-v1", rules=rule,
                                           rows=evaluations))
    card = dict(schema="fetch-lower-monitor-candidate-v1", status="selected" if selected else "abstain",
                selected=selected, rules=rule,
                sources=dict(profile_decision=digest(HERE/"results/phase3-8-profile/decision.json"),
                             train_receipt=digest(TRAIN/"receipt.json"),
                             train_grade=digest(GRADE/"verification.json"),
                             development_grade=digest(HERE/"results/phase3-5-grade/verification.json"),
                             selector=digest(Path(__file__)),
                             monitor=digest(HERE/"evolution_monitor.py"),
                             grid=digest(out/"evaluation.json")))
    write_json(out/"candidate.json", card)
    print("Selected", selected["name"] if selected else "abstain", flush=True)
    if selected:
        print(json.dumps(selected, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    select(parser.parse_args().out)
