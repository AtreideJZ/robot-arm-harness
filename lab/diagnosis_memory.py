"""3.6.5. Fit a small diagnostic memory on paired historical interventions only."""
import json
from math import isfinite
from pathlib import Path
from blind_data import RESULTS, encode, require, sha, write
from second_agent import choose
from verify_agent import propose

MODES = ("empty", "adaptive", "direct_quality", "direct_adaptive", "learned")
MIN_STARTS = 4
SCHEMA = "diagnostic-v1"


def opening(q):
    """Mean joint change in 0.1 mm from pre-conflict to final visible observation."""
    step = q["at_step"]
    joints = {i: v for src, i, _, key, v in q["refs"]
              if src == "observations" and key == "joints"}
    require(step - 1 in joints and max(joints) >= step, "missing observed joints")
    before, after = joints[step - 1], joints[max(joints)]
    for pair in (before, after):
        require(len(pair) == 2 and all(type(x) in (int,float) and isfinite(x) for x in pair),
                "invalid joints")
    return round(5000 * (sum(after) - sum(before)))


def fit(examples):
    """One contiguous interval. Reward rescued placements, penalize unnecessary fast trials."""
    xs = sorted({e["delta"] for e in examples})
    best = None
    for i, x in enumerate(xs):
        for j in range(i, len(xs)):
            group = [e for e in examples if x <= e["delta"] <= xs[j]]
            wins = [e for e in group if not e["base"] and e["fast"]]
            if len({e["seed"] for e in wins}) < MIN_STARTS or any(
                    e["base"] and not e["fast"] for e in group):
                continue
            score = 2 * len(wins) - len(group)
            lo = (xs[i-1]+x)/2 if i else x
            hi = (xs[j]+xs[j+1])/2 if j+1 < len(xs) else xs[j]
            rank = (score, -len(group), x-xs[j], -x)
            if score > 0 and (best is None or rank > best[0]):
                best = rank, dict(lo=lo, hi=hi, wins=len(wins), support=len(group), score=score)
    return best[1] if best else None


def supported(rows):
    wins = [e for e in rows if not e["base"] and e["fast"]]
    losses = sum(e["base"] and not e["fast"] for e in rows)
    starts = len({e["seed"] for e in wins})
    return dict(n=len(rows), wins=len(wins), losses=losses, starts=starts,
                enable=starts >= MIN_STARTS and len(wins)*2 > len(rows) and not losses)


def train():
    sources, pairs, follow, harms = {}, [], {}, []
    for split in ("archive", "fresh", "check"):
        root = RESULTS / ("phase3-6-4-" + split)
        path = root / "cases.jsonl"
        require(sha(path) == json.loads((root/"verification.json").read_bytes())["cases"], "grade drift")
        sources[str(path.relative_to(RESULTS).as_posix())] = sha(path)
        if split != "check":
            old = RESULTS / ("phase3-6-3-" + split + "-grade") / "cases.jsonl"
            require(sha(old) == json.loads((root/"design.json").read_bytes())["old"], "old grade drift")
            sources[old.relative_to(RESULTS).as_posix()] = sha(old)
            for r in map(json.loads, old.read_bytes().splitlines()):
                if r["arms"]["none"]["controlled"] and not r["arms"]["target"]["controlled"]:
                    harms.append(dict(split=split, seed=r["seed"], name=r["name"]))
        for r in map(json.loads, path.read_bytes().splitlines()):
            f = r["records"]["adaptive"]["feedback"]
            m, a = r["metrics"], f["action"]
            if a not in ("target", "dense"):
                continue
            source = dict(split=split, seed=r["seed"], name=r["name"], phase=r["phase"])
            require(m["once"]["steps"] == [a] and f["controlled"] == m["once"]["controlled"],
                    "unmatched baseline")
            if a == "target" and r["phase"] == 38:
                require(m["direct"]["steps"] == ["fast"], "missing paired trial")
                pairs.append(dict(**source, delta=opening(r["input"]), base=f["controlled"],
                                  fast=m["direct"]["controlled"]))
            if not f["controlled"]:
                require(m["retry"]["steps"] == [a, "fast"], "missing retry")
                # Collapse duplicate views on the same physical contrast.
                key = (r["seed"], r["name"], a)
                row = dict(**source, action=a, seen=bool(f["discrepancies"]),
                           corrected=bool(f["corrections"]), base=False, fast=m["retry"]["controlled"])
                if key in follow:
                    require(dict(row,phase=follow[key]["phase"]) == follow[key], "inconsistent views")
                else:
                    follow[key] = row
    require(len({(e["seed"],e["name"]) for e in pairs}) == len(pairs), "duplicated pairs")
    groups = {a: supported([e for e in follow.values() if e["action"] == a and
                            e["seen"] and (a == "dense" or e["corrected"])]) for a in ("dense","target")}
    unknown = supported([e for e in follow.values() if not e["seen"]])
    return (dict(schema=SCHEMA, interval=fit(pairs), retry=groups, unresolved=unknown,
                 min_starts=MIN_STARTS, sources=sources),
            dict(pairs=pairs, follow=list(follow.values()), regressions=harms))


def freeze(folder):
    memory, evidence = train()
    folder.mkdir(parents=True, exist_ok=False)
    write(folder/"evidence.json", evidence)
    write(folder/"candidate.json", memory)
    write(folder/"manifest.json", {k: sha(folder/k) for k in ("evidence.json","candidate.json")})


def load(folder, pin):
    folder = Path(folder)
    require(sha(folder/"manifest.json") == pin, "untrusted memory version")
    files = json.loads((folder/"manifest.json").read_bytes())
    require(set(files) == {"candidate.json","evidence.json"} and
            all(sha(folder/k) == v for k,v in files.items()), "changed candidate")
    model = json.loads((folder/"candidate.json").read_bytes())
    require(model["schema"] == SCHEMA and all(sha(RESULTS/k)==v for k,v in model["sources"].items()),
            "stale training set")
    return model


def initial(mode, snapshot, memory=None):
    require(mode in MODES and (mode == "learned") == (memory is not None), "wrong memory arm")
    a = propose(snapshot)["action"]
    if a == "target":
        if mode.startswith("direct"):
            return "fast"
        if memory and memory["interval"]:
            rule = memory["interval"]
            if rule["lo"] <= opening(json.loads(snapshot)) <= rule["hi"]:
                return "fast"
    return a


def next_trial(mode, snapshot, memory=None):
    require(mode in MODES and (mode == "learned") == (memory is not None), "wrong memory arm")
    decision = choose("adaptive", snapshot)
    if decision["action"] != "fast" or mode in ("adaptive","direct_adaptive"):
        return decision
    action = json.loads(snapshot)["action"]
    if memory and memory["retry"][action]["enable"]:
        return dict(action="fast", reason="paired_history_" + action)
    return dict(action=None, reason="no_retry_rule")
