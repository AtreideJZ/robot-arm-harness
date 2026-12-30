"""4.0.1. Freeze paired layouts, enforce spending, compare and release from bound evidence."""
import argparse
from pathlib import Path

from audit_online import read
from blind_data import encode, require, sha, write
from demo import HERE
from round_policy import BASELINES, PRIMARY_PHASE, generation_rule, select, summarize
import round_experiment as engine

RESULTS = HERE/"results"
TRAIN = RESULTS/"phase4-0-train-v10"
HISTORY = RESULTS/"phase4-0-budget-v2-final/design.json"
TRAIN_HASH = "99ebc98fd58a3a8a40c8883d0b985f98130cc8ea0a322d357943fc1b33ad5d8a"
HISTORY_HASH = "f397cadf3722b2c8e486c7393573958348ce51931caa9bcc418f00331b3c5356"
BOUNDS = {"r1": (12600000, 12800000), "r2": (12800000, 13000000), "final": (13000000, 13200000)}
ARMS = ("targeted", "random")
CAP = dict(original=80, selected_verification_cap=160, per_arm_budget=240,
           shared_physical_cap=320, max_per_instance=2)
BUDGET = ("Per mode and phase: 80 originals plus at most 160 verifications, including none. "
          "Across both modes and phases: at most 320 shared physical runs per batch. "
          "Physical replay and separate clean prefix audits reported outside policy cost.")


def prior():
    require(sha(HISTORY) == HISTORY_HASH and sha(TRAIN/"verification.json") == TRAIN_HASH,
            "Archived calibration or history changed")
    d = read(HISTORY)
    excluded = set(d["excluded"]) | {x["start_id"] for x in d["layouts"]}
    require(len(excluded) == 1776, "Incomplete historical exclusion")
    interrupted = RESULTS/"phase4-0-1"
    require(sha(interrupted/"manifest.json") == "c306129b52cb868b2c55ceb619f6122e9b39054be008be6edad054606e520349",
            "Interrupted freeze changed")
    for key_name, checksum in read(interrupted/"manifest.json")["designs"].items():
        p = interrupted/"protocol"/key_name/"design.json"
        require(sha(p) == checksum, "Changed interrupted layouts")
        excluded.update(x["start_id"] for x in read(p)["layouts"])
    require(len(excluded) == 2016, "Incomplete exclusions")
    v = read(TRAIN/"verification.json")
    require(sha(TRAIN/"cases.jsonl") == v["cases"], "Training archive changed")
    import json
    rows = [json.loads(x) for x in (TRAIN/"cases.jsonl").read_bytes().splitlines()]
    for n in (1, 2):
        choice = select(rows, n)
        rule = generation_rule(rows, n, choice["selected"])
        require(choice["improved"] and rule == v["generation_rules"][str(n)], "Selection drift")
    return excluded, v["generation_rules"]


def key(split, arm):
    return "final" if split == "final" else f"{split}-{arm}"


def designs():
    excluded, rules = prior()
    sources = engine.sources()
    runtime = read(TRAIN/"design.json")["runtime"]
    require(encode(runtime) == encode(engine.fingerprint()), "Runtime changed")
    for split, bounds in BOUNDS.items():
        n = 1 if split == "r1" else 2
        rule = rules[str(n)]
        base = "layered" if split == "final" else BASELINES[n]
        layouts = engine.sample_layouts(split, excluded, bounds)
        ids = {x["start_id"] for x in layouts}
        require(len(layouts) == len(ids) == CAP["original"] and not excluded & ids, "Start overlap")
        for arm in (("targeted",) if split == "final" else ARMS):
            c = dict(schema="fetch-4.0.1", split=split, arm=arm, instances=80, seed_range=list(bounds),
                     **CAP, budget=BUDGET, primary=PRIMARY_PHASE[n], training=TRAIN_HASH,
                     history=HISTORY_HASH, phases=[0, 38],
                     unexposed="Keep pre-injection stops in denominator as failures, no replacements",
                     comparison="Targeted gain > random gain, no losses on either arm or view",
                     final="Both comparisons passed, positive gains on both views, no losses")
            yield key(split, arm), dict(contract=c, excluded=sorted(excluded), round=n, rule=rule,
                modes=[base, rule["candidate"]], sources=sources, runtime=runtime, fixtures=engine.FIXTURES,
                max_verifications=2, development=False, model=dict(threshold=engine.THRESHOLD),
                layouts=engine.assignment(split, arm, layouts, rule))
        excluded.update(ids)


def freeze(root):
    root.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for name, d in designs():
        folder = root/"protocol"/name
        folder.mkdir(parents=True)
        write(folder/"design.json", d)
        hashes[name] = sha(folder/"design.json")
    write(root/"manifest.json", dict(version="4.0.1", created=engine.datetime.now().astimezone().isoformat(),
                                    designs=hashes, budget=CAP, history=HISTORY_HASH))
    print("Frozen", sha(root/"manifest.json"), flush=True)


def manifest(root):
    path = root/"manifest.json"
    m = read(path)
    require(m["version"] == "4.0.1" and m["budget"] == CAP and m["history"] == HISTORY_HASH,
            "Wrong protocol")
    for name, expected in designs():
        p = root/"protocol"/name/"design.json"
        require(sha(p) == m["designs"][name] and read(p) == expected, "Changed allocation: "+name)
    return sha(path)


def validate_entry(protocol, out, d):
    root = protocol.parent.parent
    name = key(d["contract"]["split"], d["contract"]["arm"])
    require(protocol == root/"protocol"/name and out == root/name, "Unexpected batch paths")
    manifest(root)
    if d["contract"]["split"] != "r1":
        check_card(root, 1)
    if name == "final":
        check_card(root, 2)


def check_plan(d, rows):
    c = d["contract"]
    require(all(c.get(k) == v for k, v in CAP.items()), "Budget policy changed")
    expected = {(x["seed"], x["name"], phase) for x in d["layouts"] for phase in (0, 38)}
    require(len(rows) == len(expected) == 160 and
            {(r["seed"], r["name"], r["phase"]) for r in rows} == expected, "Incomplete coverage")
    plans = [{}, {}]
    for r in rows:
        for m in d["modes"]:
            if "metrics" in r:
                steps = r["metrics"][m]["steps"]
            else:
                steps = [r["first"][m]] + ([r["second"][m]] if r["second"][m] else [])
            require(1 <= len(steps) <= c["max_per_instance"] and set(steps) <= {"none","dense","fast"},
                    "Out-of-contract verification")
            for plan, action in zip(plans, steps):
                plan.setdefault((r["seed"], r["name"]), set()).add(action)
    count = 80 + sum(len(acts) for plan in plans for acts in plan.values())
    require(count <= c["shared_physical_cap"], "Joint budget exceeded")
    return count


def validate_metrics(d, rows, metrics):
    c = d["contract"]
    actual = check_plan(d, rows)
    base = d["modes"][0]
    require(metrics == summarize(rows, d["modes"], {0:base, 38:base}), "Metrics changed")
    totals = {}
    for mode, views in metrics.items():
        totals[mode] = {}
        for phase, v in views.items():
            require(v["n"] == c["original"] and v["trials"] <= c["selected_verification_cap"]
                    and c["original"] + v["trials"] <= c["per_arm_budget"], "Per-view budget exceeded")
            totals[mode][phase] = c["original"] + v["trials"]
    unexposed = [r["seed"] for r in rows if r["phase"] == 0 and r["name"] != "clean"
                 and r["original"]["steps"] < 66]
    return dict(original_plus_verification=totals, physical=actual, unexposed=unexposed)


def evidence(root, name):
    import json
    folder = root/name
    path = folder/"verification.json"
    v = read(path)
    d = read(folder/"design.json")
    require(sha(folder/"design.json") == v["design"] == read(root/"manifest.json")["designs"][name]
            and sha(folder/"cases.jsonl") == v["cases"] and not v["skipped"]
            and v["split"] == d["contract"]["split"] and v["arm"] == d["contract"]["arm"]
            and v["sources"] == d["sources"], "Wrong grade or input batch")
    rows = [json.loads(x) for x in (folder/"cases.jsonl").read_bytes().splitlines()]
    require(validate_metrics(d, rows, v["metrics"]) == v["costs"], "Cost mismatch")
    audit = read(folder/"audit.json")
    require(audit["grade"] == sha(path) and audit["episodes"] == v["costs"]["physical"]
            and audit["exact"] and audit["prefix_checks"] == 40, "Missing replay evidence")
    for k, h in audit["files"].items():
        require(sha(folder/k) == h, "Changed raw record: "+k)
    return v, dict(grade=sha(path), audit=sha(folder/"audit.json"))


def card(root, n):
    h = manifest(root)
    values, refs = {}, {}
    losses = 0
    for arm in ARMS:
        name = f"r{n}-{arm}"
        v, refs[arm] = evidence(root, name)
        candidate = read(root/name/"design.json")["rule"]["candidate"]
        views = v["metrics"][candidate]
        values[arm] = views[str(PRIMARY_PHASE[n])]
        losses += sum(x["lost"] + x["original_lost"] for x in views.values())
    return dict(round=n, manifest=h, baseline=BASELINES[n], candidate=candidate, phase=PRIMARY_PHASE[n],
                evidence=refs, losses=losses, **values,
                passed=values["targeted"]["gained"] > values["random"]["gained"] and losses == 0)


def compare_round(targeted, random, out):
    root = targeted.parent
    n = read(targeted/"design.json")["round"]
    require(n in (1,2) and [targeted, random, out] ==
            [root/f"r{n}-{x}" for x in (*ARMS, "comparison")], "Mixed comparison paths")
    value = card(root, n)
    out.mkdir(exist_ok=False)
    write(out/"comparison.json", value)
    print("Comparison", n, value["passed"], *(value[x]["gained"] for x in ARMS), flush=True)


def check_card(root, n):
    recorded = read(root/f"r{n}-comparison"/"comparison.json")
    require(recorded == card(root, n) and recorded["passed"] is True, "Unverified round")
    return recorded


def run(root):
    from round_audit import audit
    from round_release import release
    if not root.exists():
        freeze(root)
    manifest(root)
    cards = []
    for split in BOUNDS:
        for arm in (("targeted",) if split == "final" else ARMS):
            name = key(split, arm)
            folder = root/name
            if not folder.exists():
                engine.collect(root/"protocol"/name, folder)
            if not (folder/"audit.json").exists():
                audit(folder)
            evidence(root, name)
        if split != "final":
            comparison = root/(split+"-comparison")
            if not comparison.exists():
                compare_round(root/(split+"-targeted"), root/(split+"-random"), comparison)
            check_card(root, int(split[-1]))
            cards.append(comparison)
    release(cards, root/"final", root/"release")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "run", "verify"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if args.action == "verify":
        from round_release import verify
        verify(root)
    else:
        (freeze if args.action == "freeze" else run)(root)
