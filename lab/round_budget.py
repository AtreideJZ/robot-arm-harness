"""4.0 budget-v2: fresh starts, unchanged policies, explicit two-verification allowance."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json
from round_policy import BASELINES, PRIMARY_PHASE
import round_experiment as base
from round_release import release as release_decision

ORIGINAL_CONTRACT = base.contract
ORIGINAL_HISTORY = base.history

RANGES_V2 = dict(r2=(11_500_000, 11_700_000), final=(11_700_000, 11_900_000))
PRIOR = tuple(HERE/path for path in (
    "results/phase4-0-train-v10", "results/phase4-0-protocol-v2/r1-targeted",
    "results/phase4-0-protocol-v2/r1-random", "results/phase4-0-protocol-v2/r2-targeted",
    "results/phase4-0-protocol-v2/r2-random", "results/phase4-0-final-design"))


def contract_v2(split, arm, previous, source_hashes=None):
    result = ORIGINAL_CONTRACT(split, arm, previous, source_hashes)
    result.update(schema="fetch-two-round-curriculum-budget-v2",
                  per_arm_budget=240, selected_verification_cap=160,
                  budget="Per arm 80 original plus at most 160 selected-candidate executions, "
                         "including original repeats and at most two verification runs per instance.",
                  budget_reason="The inherited inspect_all policy can require unchanged review plus fast "
                                "correction. This allowance is declared before the fresh round-2/final runs; "
                                "policies, cells, thresholds and candidate ordering are unchanged.")
    return json_safe(result)


def json_safe(value):
    import json
    return json.loads(json.dumps(value, allow_nan=False))


def history_v2(previous):
    ids = ORIGINAL_HISTORY([])
    for folder in previous:
        path = HERE/folder/"design.json"
        design = read(path)
        c = design["contract"]
        original_range = base.RANGES[c["split"]]
        base.RANGES[c["split"]] = tuple(c["seed_range"])
        try:
            expected = (contract_v2 if c["schema"].endswith("budget-v2") else ORIGINAL_CONTRACT)(
                c["split"], c["arm"], c["previous"], c["sources"])
        finally:
            base.RANGES[c["split"]] = original_range
        if digest(path) != read(HERE/folder/"receipt.json")["design_sha256"] or c != expected:
            differences = [key for key in c.keys() | expected.keys() if c.get(key) != expected.get(key)]
            raise ValueError(f"Changed prior design or budget contract: {folder}: {differences}")
        ids.update(design["excluded"])
        ids.update(x["start_id"] for x in design["layouts"])
    return ids


def prepare(out):
    out.mkdir(parents=True, exist_ok=False)
    previous = [path.relative_to(HERE) for path in PRIOR]
    for arm in ("targeted", "random"):
        design = make_design("r2", arm, previous)
        folder = out/f"r2-{arm}"
        folder.mkdir()
        write_json(folder/"design.json", design)
        write_json(folder/"receipt.json", dict(design_sha256=digest(folder/"design.json"),
                                               instances=80, per_arm_budget=240))
    previous.extend((out/f"r2-{arm}").relative_to(HERE) for arm in ("targeted", "random"))
    design = make_design("final", "targeted", previous)
    folder = out/"final"
    folder.mkdir()
    write_json(folder/"design.json", design)
    write_json(folder/"receipt.json", dict(design_sha256=digest(folder/"design.json"),
                                           instances=80, per_arm_budget=240))
    if not (out.parent/"phase4-0-superseded/assessment.json").exists():
        superseded(out.parent/"phase4-0-superseded")
    print("Fresh budget-v2 round 2 and final frozen", flush=True)


def make_design(split, arm, previous):
    excluded = history_v2(previous)
    rule = read(PRIOR[0]/"verification.json")["generation_rules"]["2"]
    layouts = base.assignment(split, arm, base.sample_layouts(split, excluded), rule)
    if set(excluded) & {x["start_id"] for x in layouts}:
        raise ValueError("Fresh split reused a start")
    return dict(created=base.datetime.now().astimezone().isoformat(),
                contract=contract_v2(split, arm, previous), excluded=sorted(excluded),
                layouts=layouts, fixtures=base.FIXTURES, model=dict(threshold=base.THRESHOLD),
                rule=rule, sources=base.sources(), runtime=base.fingerprint(),
                modes=["layered", rule["candidate"]] if split == "final"
                else [BASELINES[2], rule["candidate"]],
                max_verifications=2, development=False, round=2)


def collect(protocol, out):
    old_contract, old_history = base.contract, base.history
    base.contract, base.history = contract_v2, history_v2
    try:
        base.collect(protocol, out)
    finally:
        base.contract, base.history = old_contract, old_history
    design, grade = read(out/"design.json"), read(out/"verification.json")
    candidate = design["rule"]["candidate"]
    phase = str(PRIMARY_PHASE[design["round"]])
    trials = grade["metrics"][candidate][phase]["trials"]
    if trials > 160 or grade["split"] == "final" and grade["metrics"]["layered"][phase]["trials"] > 160:
        raise ValueError("Selected candidate exceeds budget-v2")
    print("Selected candidate executions within budget-v2", trials, flush=True)


def superseded(out):
    rows = []
    for name in ("r2-targeted", "r2-random", "final"):
        grade = read(HERE/f"results/phase4-0-{name}/verification.json")
        candidate = read(HERE/f"results/phase4-0-{name}/design.json")["rule"]["candidate"]
        phase = str(PRIMARY_PHASE[read(HERE/f"results/phase4-0-{name}/design.json")["round"]])
        trials = grade["metrics"][candidate][phase]["trials"]
        rows.append(dict(batch=name, candidate=candidate, phase=int(phase),
                         selected_executions=trials, cap=80, exceeded=trials > 80))
    if not all(row["exceeded"] for row in rows):
        raise ValueError("Expected all superseded round-2/final candidates to exceed the old cap")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"assessment.json", dict(schema="fetch-two-round-superseded-budget-v1",
               accepted=False, reason="selected_verification_exceeds_80",
               rows=rows, replacement="phase4-0-release-v2",
               note="Original outcomes remain archived; the earlier acceptance is not valid under the old cap"))
    print("Recorded superseded budget outcome", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--collect", type=Path)
    mode.add_argument("--compare", type=Path)
    mode.add_argument("--release", action="store_true")
    mode.add_argument("--replay", type=Path)
    parser.add_argument("--random", type=Path)
    parser.add_argument("--r1-comparison", type=Path)
    parser.add_argument("--r2-comparison", type=Path)
    parser.add_argument("--final", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base.RANGES.update(RANGES_V2)
    if args.prepare:
        prepare(args.out)
    elif args.collect:
        collect(args.collect, args.out)
    elif args.compare:
        base.compare(args.compare, args.random, args.out)
    elif args.release:
        release_decision([args.r1_comparison, args.r2_comparison], args.final, args.out)
    else:
        base.replay(args.replay, args.out)
