"""3.9 learn a reset-only task-generation rule from the 3.7 training profile."""
import argparse
import json
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json
from harness.checkpoints import POINTS

TRAIN = HERE/"results/phase3-7-grade"
PROFILE = HERE/"results/phase3-8-profile"


def features(layout):
    order = layout["reset_global_order"]
    first = dict(POINTS)[order[0]]
    start = layout["reset_xy"]
    dx = start[0]-first[0]
    leg = layout["first_legs_m"][order[0]]
    return dict(west_m=dx, first_leg_m=leg, west_x_leg_m2=dx*leg,
                abs_west_m=abs(dx), goal_west_m=start[0]-layout["goal_xyz"][0])


def learn(cases):
    rows = [(features(r), bool(r["gate_reason"] == "possible_slip")) for r in cases
            if r["task"] == "place" and r["revision_kind"] == "free"]
    if len(rows) != 40 or sum(y for _,y in rows) != 4:
        raise ValueError("Unexpected training population")
    candidates = []
    for name in rows[0][0]:
        values = sorted({x[name] for x,_ in rows})
        thresholds = [(a+b)/2 for a,b in zip(values, values[1:])]
        for threshold in thresholds:
            for direction in ("at_least", "below"):
                def predicted(x):
                    return x[name] >= threshold if direction == "at_least" else x[name] < threshold
                tp = sum(y and predicted(x) for x,y in rows)
                fp = sum(not y and predicted(x) for x,y in rows)
                fn = sum(y and not predicted(x) for x,y in rows)
                tn = sum(not y and not predicted(x) for x,y in rows)
                positives = tp+fp
                if positives < 4 or tp+tn < 4:
                    continue
                f1 = 2*tp/(2*tp+fp+fn)
                candidates.append(dict(feature=name, direction=direction, threshold=threshold,
                                       tp=tp, fp=fp, fn=fn, tn=tn, f1=f1,
                                       predicted=positives))
    candidates.sort(key=lambda r:(-r["f1"], -r["tp"], r["predicted"], r["feature"], r["direction"]))
    if not candidates or candidates[0]["tp"] < 2:
        raise ValueError("No discriminative reset-only rule")
    return candidates[0], candidates


def matches(rule, values):
    return values[rule["feature"]] >= rule["threshold"] if rule["direction"] == "at_least" \
        else values[rule["feature"]] < rule["threshold"]


def emit(out):
    verification = read(TRAIN/"verification.json")
    cases = [json.loads(s) for s in (TRAIN/"cases.jsonl").read_text(encoding="utf-8").splitlines()]
    profile = read(PROFILE/"profile.json")
    if digest(TRAIN/"cases.jsonl") != verification["cases_sha256"] \
            or profile["source"]["cases"] != verification["cases_sha256"]:
        raise ValueError("Changed training evidence")
    selected, candidates = learn(cases)
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"rule.json", dict(schema="fetch-targeted-task-rule-v1", selected=selected,
               candidates=candidates, source_grade_sha256=digest(TRAIN/"verification.json"),
               source_profile_sha256=digest(PROFILE/"profile.json"),
               evidence_scope="3.7 train only; no 3.8 validation/test outcomes",
               features="Public reset XY, fixed checkpoint XY and global route order only"))
    print(json.dumps(selected, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    emit(parser.parse_args().out)
