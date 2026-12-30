"""Paired CPU Fetch runs for active stopping and a single empty-grasp retry."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import gzip
from hashlib import sha256
from importlib.metadata import version
import json
from math import dist
from pathlib import Path
import sys

import arm
from audit_shadow import EXTRA, physical_label
from demo import HERE, write_json, write_jsonl
from harness import loop
from harness.checks import Limits
from harness.fetch import open_fetch

STATIONARY = [0., 0., 0., -1.]


def run(task, seed, **options):
    actions, decisions, checks = [], [], []
    result, trace = loop.run(task, seed, events=actions, decisions=decisions,
                             checks=checks, **options)
    if len(trace) != len(checks) or len(actions) != len(trace) - 1:
        raise AssertionError("Every issued action must account for one state transition")
    for i, (r, a, c) in enumerate(zip(trace[1:], actions, checks[:-1], strict=True), 1):
        if (r["step"], a["step"], c["executed_step"], r["action"]) != (i, i, i, a["applied_action"]):
            raise AssertionError("Step or applied action mismatch")
    if checks[-1]["executed_step"] is not None:
        raise AssertionError("Terminal decision issued an action")
    return dict(result=result, trace=trace, actions=actions, decisions=decisions, checks=checks)


def stationary_probe(task, seed, prefix, horizon):
    """Separate physical follow-up. Verify the replayed prefix before using the new tail."""
    with open_fetch(task, seed) as env:
        for r in prefix[1:]:
            env.step(r["stage"], r["action"])
        for _ in range(horizon - (len(prefix) - 1)):
            env.step("stationary", STATIONARY)
    _, trace = env.result("stop_probe")
    if trace[:len(prefix)] != prefix:
        raise AssertionError("Stopped prefix failed to reproduce")
    return trace[len(prefix):]


def path_xy(rows):
    return sum(dist(a["grip"][:2], b["grip"][:2]) for a, b in zip(rows, rows[1:]))


def compare(task, seed, mode, budget=50, pulse=None, miss=None):
    options = dict(max_steps=budget, drop_step=pulse, miss=miss)
    if mode == "stop":
        a = run(task, seed, **options)
        b = run(task, seed, enforce=True, **options)
    elif mode == "retry":
        a = run(task, seed, enforce=True, **options)
        b = run(task, seed, enforce=True, retry_once=True, **options)
    else:
        raise ValueError(mode)
    sa, sb = a["result"], b["result"]
    if sa["max_steps"] != budget or sb["max_steps"] != budget:
        raise AssertionError("Different physical budgets")
    shared = min(sa["steps"], sb["steps"])
    if (a["trace"][:shared+1] != b["trace"][:shared+1] or
            a["actions"][:shared] != b["actions"][:shared]):
        raise AssertionError("First physical difference precedes the decision")
    row = dict(task=task, seed=seed, mode=mode, budget=budget, pulse=pulse, miss=miss,
               equal_prefix_steps=shared, a_steps=sa["steps"], b_steps=sb["steps"],
               a_success=sa["success"], b_success=sb["success"],
               a_reason=sa["end_reason"], b_reason=sb["end_reason"],
               attempts=b["decisions"][-1]["attempt_id"])
    tail = []
    if pulse is not None:
        if (shared != pulse or sb["end_reason"] != "gate_blocked" or
                b["checks"][-1]["intent"]["stage"] != a["trace"][shared+1]["stage"] or
                b["checks"][-1]["gate"]["allow"] or row["attempts"] != 1):
            raise AssertionError("Intervention did not remove the first denied action")
        tail = stationary_probe(task, seed, b["trace"], sa["steps"])
        row.update(reference=physical_label(a["trace"])["label"],
                   denied=a["trace"][shared+1]["stage"], removed=sa["steps"]-shared,
                   continued_xy_m=path_xy(a["trace"][shared:]),
                   stopped_xy_m=path_xy([b["trace"][-1], *tail]),
                   continued_table=next((r["step"] for r in a["trace"][shared:] if r["table"]), None),
                   stopped_table=next((r["step"] for r in tail if r["table"]), None),
                   stopped_final_fingers=tail[-1]["fingers"],
                   stopped_final_table=tail[-1]["table"])
    elif miss:
        if (shared != 21 or sa["end_reason"] != "lift_not_confirmed"
                or a["checks"][-1]["monitor"]["verdict"] != "empty"):
            raise AssertionError("Missing initial empty lift")
        if budget == 50:
            if sb["end_reason"] != "retry_budget_insufficient" or row["attempts"] != 1:
                raise AssertionError("Retry exceeded the short budget")
        else:
            if (row["attempts"] != 2 or b["trace"][22]["stage"] != "approach"
                    or b["checks"][21]["retry_source"]["verdict"] != "empty"):
                raise AssertionError("Expected one new Pick from the last observation")
            second = b["trace"][42]
            row.update(second_lift=second["fingers"] == 2 and not second["table"]
                       and second["block"][2] - b["trace"][0]["block"][2] >= .08,
                       final_error_m=sb["final_error_m"])
            if miss == "always" and (sb["end_reason"] != "retry_exhausted" or sb["steps"] != 42):
                raise AssertionError("Persistent miss did not stop after two tries")
    elif sa != sb or row["attempts"] != 1:
        raise AssertionError("Clean run changed")
    return dict(case=row, a=a, b=b, stationary_tail=tail)


def summarize(rows):
    drops = [r for r in rows if r["pulse"]]
    groups = {}
    for mode, n, miss in (("stop", 50, None), ("retry", 80, None), ("retry", 50, "first"),
                          ("retry", 80, "first"), ("retry", 80, "always")):
        group = [r for r in rows if not r["pulse"] and
                 (r["mode"], r["budget"], r["miss"]) == (mode, n, miss)]
        groups[f"{mode}_{n}_{miss or 'normal'}"] = dict(
            pairs=len(group), a_success=sum(r["a_success"] for r in group),
            b_success=sum(r["b_success"] for r in group),
            b_reasons=dict(Counter(r["b_reason"] for r in group)),
            second_lifts=sum(r.get("second_lift", False) for r in group))
    return dict(pairs=len(rows), groups=groups, drop=dict(
        pairs=len(drops), stopped=sum(r["b_reason"] == "gate_blocked" for r in drops),
        denied=dict(Counter(r["denied"] for r in drops)),
        baseline_labels=dict(Counter(r["reference"] for r in drops)),
        removed_task_actions=sum(r["removed"] for r in drops),
        continued_xy_m=sum(r["continued_xy_m"] for r in drops),
        stopped_xy_m=sum(r["stopped_xy_m"] for r in drops),
        touched_table_continued=sum(r["continued_table"] is not None for r in drops),
        touched_table_stopped=sum(r["stopped_table"] is not None for r in drops),
        two_fingers_at_probe_end=sum(r["stopped_final_fingers"] == 2 for r in drops),
        a_success=sum(r["a_success"] for r in drops), b_success=sum(r["b_success"] for r in drops)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=False)
    sources = [Path(__file__), HERE/"arm.py", HERE/"demo.py", HERE/"audit_shadow.py",
               HERE/"uv.lock", *sorted((HERE/"harness").glob("*.py"))]
    write_json(out/"manifest.json", dict(
        start=datetime.now().astimezone().isoformat(), env=arm.ENV_ID, cli=sys.argv[1:],
        python=sys.version.split()[0], limits=asdict(Limits()), stationary_probe=STATIONARY,
        seeds=arm.SEEDS, extra=EXTRA, pulses=list(range(22, 35)), budgets=[50, 80],
        versions={k: version(k) for k in ("gymnasium", "gymnasium-robotics", "mujoco", "numpy")},
        sha256={p.relative_to(HERE).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sources}))
    rows = []
    with gzip.open(out/"raw.jsonl.gz", "xt", encoding="utf8") as raw:
        for task, seed0 in arm.SEEDS.items():
            for seed in (seed0, *EXTRA[task]):
                cases = [dict(mode="stop", pulse=s) for s in (None, *range(22, 35))]
                cases.extend(dict(mode="retry", budget=n, miss=m) for n, m in
                             ((80, None), (50, "first"), (80, "first"), (80, "always")))
                for kwargs in cases:
                    record = compare(task, seed, **kwargs)
                    rows.append(record["case"])
                    raw.write(json.dumps(record, allow_nan=False) + "\n")
                print(f"{task} seed {seed} verified", flush=True)
    write_jsonl(out/"cases.jsonl", rows)
    summary = summarize(rows)
    write_json(out/"verification.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
