"""4.1. Single-edit updates. Only the task sampler uses cell labels."""
from collections import Counter
import random

from blind_data import encode, require
from round_experiment import CELLS, THRESHOLD
from round_policy import request, follow
from release_probe import position

CUTS = {"base": THRESHOLD, "25.5": 25.5, "25.0": 25., "24.5": 24.5, "all": 0.}
ARMS = ("targeted", "random")


def options(current):
    cut, _, stop = current.partition("+")
    require(cut in CUTS and current in (cut, cut+"+stop"), "invalid version")
    # At most one change per round. Never raise a cutoff or remove a stop check.
    return [current] + [c+("+stop" if stop else "") for c in CUTS if CUTS[c] < CUTS[cut]] + (
        [] if stop else [cut+"+stop"])


def first(q, version, phase):
    options(version)
    cut = version.split("+")[0]
    snapshot = encode(q)
    mm = position(snapshot)
    if version.endswith("+stop") and q["symptom"] == "gate_stop":
        return dict(first="none" if q["finding"] == "target" else "dense",
                    review=True, inherited="stopped")
    return request(snapshot, CUTS[cut], "inspect_all" if cut == "all" else "layered", phase)


def next_action(q, version, req, receipt):
    if req["inherited"] == "stopped":
        require(q["symptom"] == "gate_stop" and type(receipt["mismatch"]) is bool,
                "invalid stop receipt")
        return "fast" if q["finding"] == "target" or receipt["mismatch"] else None
    return follow(encode(q), CUTS[version.split("+")[0]], req, encode(receipt), None)


def delta(rows, before, after, phase):
    group = [r for r in rows if r["phase"] == phase]
    old = [r["metrics"][before]["controlled"] for r in group]
    metrics = [r["metrics"][after] for r in group]
    new = [m["controlled"] for m in metrics]
    require(all(1 <= len(m["steps"]) <= 2 for m in metrics), "verification budget exceeded")
    return dict(n=len(group), before=sum(old), controlled=sum(new),
                gained=sum(b and not a for a,b in zip(old,new)),
                lost=sum(a and not b for a,b in zip(old,new)),
                original_lost=sum(r["original"]["controlled"] and not b for r,b in zip(group,new)),
                executions=len(group)+sum(len(m["steps"]) for m in metrics),
                reads=sum(m["reads"] for m in metrics))


def compare(rows, before, after):
    return {str(p):delta(rows, before, after, p) for p in (0,38)}


def choose(rows, current):
    # No task IDs, fault parameters, or results from the other arm enter this decision.
    stats = {m:compare(rows,current,m) for m in options(current)}
    def rank(m):
        a,b = stats[m].values()
        return (-a["gained"], -b["gained"], a["executions"]+b["executions"],
                a["reads"]+b["reads"], list(stats).index(m))
    eligible = [m for m,pair in stats.items() if pair["0"]["gained"] and
                not any(t["lost"] or t["original_lost"] for t in pair.values())]
    selected = min(eligible, key=rank) if eligible else current
    return dict(before=current, selected=selected, metrics=stats)


def residual(rows, version):
    return dict(sorted(Counter(r["name"] for r in rows if r["phase"] == 0 and
                               r["name"] in CELLS and not r["metrics"][version]["controlled"]).items()))


def assign(layouts, stage, arm, failures):
    final = stage == "final"
    require(len(layouts) == (120 if final else 80), "wrong split size")
    require(arm == "common" if final else arm in ARMS, "bad arm")
    rng = random.Random({"r1":4101,"r2":4102,"final":4103}[stage])
    cells = sorted(failures) if arm == "targeted" and failures else list(CELLS)
    require(set(cells) <= set(CELLS), "unknown cell")
    rng.shuffle(cells)
    seq = [cells[i%len(cells)] for i in range(len(layouts)-40)]
    rng.shuffle(seq)
    return [dict(layout,name=name) for layout,name in zip(layouts,seq+["clean"]*40,strict=True)]


def decide(rows, paths):
    comparisons = {}
    for arm in ARMS:
        one,two = paths[arm]
        table = {k:compare(rows,a,b) for k,a,b in [
            ("r1","base",one),("r2",one,two),("overall","base",two),("vs_401","all",two)]}
        passed = all(x["gained"] and not x["lost"] and not x["original_lost"]
                     for pair in table.values() for x in pair.values())
        comparisons[arm] = dict(versions=[one,two], measures=table, opt_in=passed)
    head = [compare(rows,b,a) for a,b in zip(paths["targeted"],paths["random"],strict=True)]
    def winner(pair):
        a,b = pair.values()
        if a["controlled"] == a["before"]:
            return "tie"
        if a["gained"] and not a["lost"] and not b["lost"]:
            return "targeted"
        if a["lost"] and not a["gained"] and not b["gained"]:
            return "random"
        return "mixed"
    return dict(arms=comparisons, targeted_vs_random=head, winners=list(map(winner,head)),
                defaults_changed=False)
