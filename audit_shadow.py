"""Reproduce 2.3. The physical labels are evaluated only after each episode."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

import arm
from demo import HERE, write_json, write_jsonl
from harness import loop
from harness.checks import Limits

# First six geometry-compatible seeds per task starting at 4. No outcome screening.
EXTRA = {"place": [7, 9, 11, 13, 14, 16], "hold": [5, 17, 27, 29, 30, 52]}


def first(rows, predicate):
    return next((r["step"] for r in rows if predicate(r)), None)


def physical_label(trace):
    """Independent of the injection setting, the gate, and commanded gripper values."""
    window = [r for r in trace if r["stage"] in ("carry", "lower", "hold")]
    if not window:
        return dict(label="no_carry", detached=None, fall=None, table=None)
    detached = first(window, lambda r: r["stage"] == "carry" and r["fingers"] == 0)
    table = first(window, lambda r: r["table"])
    if detached is None:
        label = "continuous" if all(r["fingers"] == 2 for r in window) else "ambiguous"
        return dict(label=label, detached=None, fall=None, table=table)
    prev = trace[detached - 1]
    after = [r for r in window if r["step"] >= detached]
    fall = first(after, lambda r: r["fingers"] == 0 and prev["block"][2] - r["block"][2] >= .05)
    regained = first(after, lambda r: r["fingers"] == 2)
    label = "ambiguous"
    if prev["fingers"] == 2 and not prev["table"]:
        if fall is not None:
            label = "fall"
        elif table is None and all(r["fingers"] == 2 for r in after[-3:]) and len(after) >= 3:
            label = "recontact"
    return dict(label=label, detached=detached, fall=fall, table=table, regained=regained)


def evaluate(task, seed, pulse, raw):
    checks, actions, decisions, old_actions, old_decisions = [], [], [], [], []
    baseline = loop.run(task, seed, events=old_actions, decisions=old_decisions, drop_step=pulse)
    result, trace = loop.run(task, seed, checks=checks, events=actions, decisions=decisions,
                             drop_step=pulse)
    if (baseline != (result, trace) or actions != old_actions or decisions != old_decisions):
        raise AssertionError(f"Shadow changed execution: {task} {seed} {pulse}")
    if len(checks) != len(trace) or any(
            c["env_step"] != i or c["monitor"]["step"] != i or
            c["executed_step"] != (i + 1 if i < len(actions) else None)
            for i, c in enumerate(checks)):
        raise AssertionError("Shadow rows do not align with physical actions")
    overrides = [a["step"] for a in actions if a["requested_action"] != a["applied_action"]]
    expected = [pulse] if pulse and any(r["stage"] == "carry" and r["step"] == pulse
                                        for r in trace) else []
    if overrides != expected:
        raise AssertionError("Unexpected actuator override")
    label = physical_label(trace)
    blocked = next((r["env_step"] for r in checks if r["gate"] and not r["gate"]["allow"]), None)
    lost = next((r["env_step"] for r in checks if r["monitor"]["verdict"] == "lost"), None)
    detached = label["detached"]
    delay = lost - detached if lost is not None and detached is not None else None
    row = dict(task=task, seed=seed, split="calibration" if seed == arm.SEEDS[task] else "extra",
               pulse=pulse, applied=bool(overrides), **label, first_block_after=blocked,
               first_lost=lost, delay_steps=delay, success=result["success"],
               steps=result["steps"], end_reason=result["end_reason"])
    raw.write(json.dumps(dict(case=row, summary=result, trace=trace, actions=actions,
                              decisions=decisions, checks=checks), allow_nan=False) + "\n")
    return row


def summarize(rows):
    falls = [r for r in rows if r["label"] == "fall"]
    return dict(runs=len(rows), labels=dict(Counter(r["label"] for r in rows)),
                pulses_applied=sum(r["applied"] for r in rows),
                normal_blocks=sum(r["first_block_after"] is not None for r in rows if not r["pulse"]),
                normal_task_successes=sum(r["success"] for r in rows if not r["pulse"]),
                loss_delay_steps=dict(Counter(str(r["delay_steps"]) for r in falls)),
                warning_at_detachment=sum(r["first_block_after"] == r["detached"] for r in falls),
                confirmed_before_table=sum(r["first_lost"] is not None and r["table"] is not None
                                           and r["first_lost"] < r["table"] for r in falls),
                touched_table=sum(r["table"] is not None for r in falls),
                other_lost=dict(Counter(r["label"] for r in rows if r["label"] != "fall"
                                        and r["first_lost"] is not None)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="A new output directory")
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    sources = [Path(__file__), HERE/"arm.py", HERE/"demo.py", HERE/"uv.lock",
               *sorted((HERE/"harness").glob("*.py"))]
    config = dict(created=datetime.now().astimezone().isoformat(), cli=sys.argv[1:],
                  env=arm.ENV_ID, max_steps=50, calibration=arm.SEEDS, extra=EXTRA,
                  limits=asdict(Limits()), pulse_steps=list(range(22, 35)),
                  sha256={p.relative_to(HERE).as_posix(): sha256(p.read_bytes()).hexdigest()
                          for p in sources})
    write_json(out/"manifest.json", config)
    rows = []
    with gzip.open(out/"raw.jsonl.gz", "xt", encoding="utf-8") as raw:
        for task, initial in arm.SEEDS.items():
            for seed in [initial, *EXTRA[task]]:
                for pulse in [None, *config["pulse_steps"]]:
                    rows.append(evaluate(task, seed, pulse, raw))
                print(f"{task} seed {seed} verified", flush=True)
    write_jsonl(out/"cases.jsonl", rows)
    summary = {s: summarize([r for r in rows if r["split"] == s])
               for s in ("calibration", "extra")}
    summary.update(total=summarize(rows), pairs_unchanged=len(rows))
    write_json(out/"verification.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
