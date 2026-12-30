"""4.0 bounded verification policies and train-only selection."""
from collections import Counter
import json

from layer_review import route as inherited_route
from release_probe import follow as inherited_follow
from release_probe import plan as inherited_plan
from release_probe import position

MODES = ("layered", "visible_plus", "inspect_all", "early_resample")
BASELINES = {1: "layered", 2: "visible_plus"}
PRIMARY_PHASE = {1: 38, 2: 0}
PREFERENCE = {1: ("visible_plus", "inspect_all", "layered"),
              2: ("early_resample", "visible_plus", "inspect_all")}


def request(snapshot, threshold, mode, phase):
    if mode not in MODES:
        raise ValueError("unknown round policy")
    mm = position(snapshot)
    if mm is None:
        return dict(first="none", review=False, inherited="legacy")
    if mode == "early_resample" and phase == 0 and json.loads(snapshot)["finding"] not in ("send", "target"):
        return dict(first="dense", review=True, inherited=None)
    if mode == "early_resample":
        mode = "visible_plus"
    inherited = "inspect_all" if mode == "inspect_all" else inherited_route(snapshot, mode)
    answer = inherited_plan(snapshot, threshold, inherited)
    return dict(**answer, inherited=inherited)


def follow(snapshot, threshold, request, receipt, metrics):
    if not request["review"]:
        return None
    if request["inherited"] is None:
        return None
    return inherited_follow(snapshot, threshold, request["inherited"], receipt)


def summarize(rows, modes=MODES, baselines=None):
    result = {}
    for mode in modes:
        phases = {}
        for phase in (0, 38):
            group = [r for r in rows if r["phase"] == phase]
            values = [r["metrics"][mode] for r in group]
            baseline = baselines[phase] if baselines else BASELINES[1 if phase == 38 else 2]
            reference = [r["metrics"][baseline] for r in group]
            phases[str(phase)] = dict(
                n=len(group), controlled=sum(v["controlled"] for v in values),
                success=sum(v["success"] for v in values), stable=sum(v["stable"] for v in values),
                gained=sum(v["controlled"] and not b["controlled"] for v, b in zip(values, reference)),
                lost=sum(not v["controlled"] and b["controlled"] for v, b in zip(values, reference)),
                original_lost=sum(not v["controlled"] and r["original"]["controlled"]
                                  for v, r in zip(values, group)),
                trials=sum(len(v["steps"]) for v in values), reads=sum(v["reads"] for v in values),
                endings=dict(Counter(r["metrics"][mode]["steps"][-1] for r in group)))
        result[mode] = phases
    return result


def select(rows, round_number):
    baseline = BASELINES[round_number]
    primary = PRIMARY_PHASE[round_number]
    modes = ("layered", "visible_plus", "inspect_all") if round_number == 1 else \
            ("visible_plus", "inspect_all", "early_resample")
    metrics = summarize(rows, modes)
    evaluations = []
    for mode in modes:
        group = metrics[mode]
        lost = sum(group[str(p)]["lost"] + group[str(p)]["original_lost"] for p in (0, 38))
        gains = group[str(primary)]["gained"]
        evaluations.append(dict(mode=mode, phases=group, primary_gains=gains, losses=lost,
                                eligible=lost == 0))
    eligible = [r for r in evaluations if r["eligible"]]
    eligible.sort(key=lambda r: (-r["phases"][str(primary)]["controlled"],
                                 sum(r["phases"][str(p)]["trials"] for p in (0, 38)),
                                 sum(r["phases"][str(p)]["reads"] for p in (0, 38)),
                                 PREFERENCE[round_number].index(r["mode"])))
    selected = eligible[0] if eligible and eligible[0]["primary_gains"] > 0 else None
    return dict(schema="fetch-round-policy-selection-v1", round=round_number,
                baseline=baseline, primary_phase=primary,
                selected=selected["mode"] if selected else baseline,
                improved=selected is not None, metrics=evaluations,
                preference=PREFERENCE[round_number],
                rule="Maximize controlled placements at this round's phase; require zero paired "
                     "losses against incumbent and unmodified control; then minimize trials and reads; "
                     "use the declared tie preference last")


def generation_rule(rows, round_number, candidate):
    baseline = BASELINES[round_number]
    phase = PRIMARY_PHASE[round_number]
    cells = {}
    for row in rows:
        if row["phase"] != phase or row["name"] == "clean":
            continue
        cell = cells.setdefault(row["name"], dict(instances=0, baseline=0, candidate=0, gains=0, losses=0))
        cell["instances"] += 1
        old = row["metrics"][baseline]["controlled"]
        new = row["metrics"][candidate]["controlled"]
        cell["baseline"] += old
        cell["candidate"] += new
        cell["gains"] += new and not old
        cell["losses"] += old and not new
    risky = sorted(name for name, value in cells.items() if value["gains"] > 0 and value["losses"] == 0)
    return dict(schema="fetch-round-generation-rule-v1", round=round_number, phase=phase,
                baseline=baseline, candidate=candidate, risky_cells=risky, cells=cells,
                source="initial train only; later random/targeted/final outcomes excluded",
                rule="Select parameter cells with at least one paired recovery and no paired loss; "
                     "sample only declared cells, never select individual seeds by outcome")
