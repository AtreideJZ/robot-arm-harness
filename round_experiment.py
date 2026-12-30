"""4.0 train, freeze and execute a two-round targeted/random curriculum."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path
import random

import gymnasium as gym

import arm
from audit_online import read
from audit_routes import digest
from blind_data import archive, encode, require
from demo import HERE, write_json
from harness.experience import fingerprint, identifier
from layer_trials import sources as inherited_sources
from round_plant import simulate, worker, check as audit_arm
from release_probe import position
from release_trials import grade as grade_row
from release_trials import model as inherited_model
from round_policy import BASELINES, MODES, PRIMARY_PHASE
from round_policy import follow, generation_rule, request, select, summarize
from second_trials import measure, plan_actions, seal
from verify_plant import as_delay
from verify_trials import submit

RANGES = dict(train=(10_300_000, 10_500_000), r1=(10_500_000, 10_700_000),
              r2=(10_900_000, 11_100_000), final=(11_300_000, 11_500_000))
CELLS = tuple(f"t{ms}v{v}" for ms in (6, 14, 24, 30) for v in (6, 12, 35, 100))
FIXTURES = {"clean": {}, **{name: dict(step=66, at=int(name.split("v")[0][1:]),
                                      strength=int(name.split("v")[1])/1000) for name in CELLS}}
THRESHOLD = inherited_model()["threshold"]


def sources():
    return {**inherited_sources(), **{name: digest(HERE/name) for name in
            ("round_experiment.py", "round_policy.py", "round_protocol.py", "round_release.py",
             "round_budget.py", "round_audit.py", "round_plant.py", "arm.py", "uv.lock",
             *(str(p.relative_to(HERE).as_posix()) for p in sorted((HERE/"harness").glob("*.py"))))}}


def run_wave(out, design, number, requests, previous):
    path = out/f"wave{number}"
    plan_digest = seal(path.with_suffix(".json"), dict(previous=previous, requests=requests))
    jobs = [(layout, [(name, design["fixtures"][name], actions)
                      for name, actions in requests[str(layout["seed"])].items()])
            for layout in design["layouts"]]
    log = path.with_suffix(".jsonl.gz")
    with ProcessPoolExecutor(max_workers=4) as pool, gzip.open(log, "xt", compresslevel=3) as stream:
        for line in pool.map(worker, jobs):
            stream.write(line+"\n")
    require(digest(path.with_suffix(".json")) == plan_digest and design["sources"] == sources(),
            "changed during physical run")
    count = sum(len(actions) for group in requests.values() for actions in group.values())
    print("Wave", number, "physical runs", count, flush=True)
    return seal(out/f"wave{number}-receipt.json", dict(plan=plan_digest, raw=digest(log), count=count))


def contract(split, arm, previous, source_hashes=None):
    return json.loads(json.dumps(dict(
        schema="fetch-two-round-curriculum-v1", split=split, arm=arm,
        instances=120 if split == "train" else 80,
        diagnostic_instances=80 if split == "train" else 40, clean_instances=40,
        phases=[0, 38], max_verifications=2, seed_range=RANGES[split], cells=CELLS,
        fixtures=FIXTURES, threshold_mm=THRESHOLD, previous=[str(p) for p in previous],
        runtime=fingerprint(), sources=source_hashes or sources(),
        sampling="First eligible natural reset; arms in a split share starts. Parameter cells "
                 "are assigned from declared lists without outcome filtering or substitutions.",
        primary="Controlled placement requires task success, two-finger contact in the last 10 ms "
                "before release, alignment, ordinary release and no early table touch.",
        selection="Round 1 uses the 38 ms view; round 2 uses the 0 ms view. Zero paired losses; "
                  "maximize controlled placements, then minimize trials and target reads.",
        comparison="Targeted primary gains must exceed same-budget random gains, with zero losses.",
        final="Open only after both comparisons pass. Require gains at both phases and zero losses "
              "against layered and the unmodified control.",
        budget="Per arm at most 80 original and 80 selected verification executions. Final at most "
               "80 layered and 80 final-candidate executions."), allow_nan=False))


def history(previous):
    path = HERE/"results/phase3-9-final-design/design.json"
    design = read(path)
    ids = set(design["excluded"])
    if len(ids) != 1096 or digest(path) != \
            read(HERE/"results/phase3-9-final-grade-v2/verification.json")["design_sha256"]:
        raise ValueError("Changed 3.9 history")
    ids.update(x["start_id"] for x in design["layouts"])
    if len(ids) != 1176:
        raise ValueError("Missing 3.9 starts")
    for folder in previous:
        path = HERE/folder/"design.json"
        design = read(path)
        c = design["contract"]
        if digest(path) != read(HERE/folder/"receipt.json")["design_sha256"] or \
                c != contract(c["split"], c["arm"], c["previous"], design["sources"]):
            raise ValueError("Changed preceding curriculum design")
        if set(design["excluded"]) & {x["start_id"] for x in design["layouts"]}:
            raise ValueError("Previous split reused a start")
        ids.update(design["excluded"])
        ids.update(x["start_id"] for x in design["layouts"])
    return ids


def sample_layouts(split, excluded, bounds=None):
    low, high = bounds or RANGES[split]
    chosen, used = [], set(excluded)
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        for seed in range(low, high):
            obs, _ = env.reset(seed=seed)
            start, goal = obs["achieved_goal"], obs["desired_goal"]
            xy, key = start[:2].tolist(), identifier(start[:2].tolist())
            if key in used or abs(start[2]-goal[2]) > .001 or dist(xy, goal[:2]) < .10:
                continue
            used.add(key)
            chosen.append(dict(seed=seed, reset_xy=xy, start_id=key,
                               goal_xy=None, goal_xyz=goal.tolist()))
            if len(chosen) == (120 if split == "train" else 80):
                return chosen
    raise ValueError("Insufficient unseen natural resets")


def assignment(split, arm, layouts, rule=None):
    if split == "train" or arm == "random":
        cells = list(CELLS)
    else:
        cells = list(rule["risky_cells"])
    if not cells:
        raise ValueError("No evidence-backed cells; do not substitute tasks")
    count = 80 if split == "train" else 40
    rng = random.Random(4000 + dict(train=0, r1=1, r2=2, final=3)[split])
    sequence = [cells[i % len(cells)] for i in range(count)]
    rng.shuffle(sequence)
    return [dict(layout, name=sequence[i] if i < count else "clean", instance=i,
                 cell=sequence[i] if i < count else "clean", arm=arm)
            for i, layout in enumerate(layouts)]


def make_design(split, arm, previous, rule=None):
    excluded = history(previous)
    rows = assignment(split, arm, sample_layouts(split, excluded), rule)
    if len({x["start_id"] for x in rows}) != len(rows) or \
            set(excluded) & {x["start_id"] for x in rows}:
        raise ValueError("Repeated or previously seen start")
    return dict(created=datetime.now().astimezone().isoformat(),
                contract=contract(split, arm, previous), excluded=sorted(excluded),
                layouts=rows, fixtures=FIXTURES, model=dict(threshold=THRESHOLD),
                rule=rule, sources=sources(), runtime=fingerprint())


def initial_rows(design, out):
    rows, skipped = [], []
    for layout, block in zip(design["layouts"], archive(out/"wave0.jsonl.gz"), strict=True):
        name = layout["name"]
        require(layout["seed"] == block["seed"] and set(block["runs"]) == {name}, "wrong assigned baseline")
        trial = block["runs"][name]["none"]
        fixture = design["fixtures"][name]
        step = fixture.get("step", 0)
        # Independent no-fault prefixes are checked in the physical audit.
        if len(trial["events"]) < step and design["contract"]["schema"] != "fetch-4.0.1":
            skipped.append([layout["seed"], name])
            continue
        audit_arm(trial, trial, fixture, "none")
        for phase in (0, 38):
            answer = submit(as_delay(trial), fixture if len(trial["events"]) >= step else {}, phase)
            rows.append(dict(seed=layout["seed"], name=name, phase=phase, **answer))
    return rows, skipped


def collect(protocol, out, training=False):
    path = protocol/"design.json"
    design = read(path)
    c = design["contract"]
    current = c["schema"] == "fetch-4.0.1"
    if current:
        from round_protocol import validate_entry
        validate_entry(protocol, out, design)
    elif design["sources"] != sources() or design["runtime"] != fingerprint() or \
            design["fixtures"] != FIXTURES or design["model"]["threshold"] != THRESHOLD or \
            c != contract(c["split"], c["arm"], c["previous"]):
        raise ValueError("Changed round implementation or contract")
    if not current and set(design["excluded"]) != history(c["previous"]):
        raise ValueError("Changed exclusions")
    rows = design["layouts"]
    if len(rows) != c["instances"] or len({x["start_id"] for x in rows}) != len(rows) or \
            any(x["name"] not in FIXTURES for x in rows):
        raise ValueError("Changed layout allocation")
    if not training:
        rule = design["rule"]
        incumbent = "layered" if c["split"] == "final" else BASELINES[rule["round"]]
        if rule is None or set(design["modes"]) != {incumbent, rule["candidate"]}:
            raise ValueError("Wrong frozen policy pair")
        out.mkdir(parents=True, exist_ok=False)
    elif not path.exists() or (out/"cases.jsonl").exists():
        raise ValueError("Training requires a fresh design-only directory")
    (out/"design.json").write_bytes(path.read_bytes())
    h = digest(out/"receipt.json") if training else seal(
        out/"receipt.json", dict(design_sha256=digest(path), instances=len(rows)))
    requests = {str(x["seed"]): {x["name"]: ["none"]} for x in rows}
    h = run_wave(out, design, 0, requests, h)
    rows, skipped = initial_rows(design, out)
    if current and (training or skipped):
        raise ValueError("No omitted or unexposed instances permitted")
    for row in rows:
        snapshot = encode(row["input"])
        row["mm"] = position(snapshot)
        row["requests"] = {m: request(snapshot, THRESHOLD, m, row["phase"]) for m in design["modes"]}
        row["first"] = {m: v["first"] for m, v in row["requests"].items()}
    h = seal(out/"first.json", dict(previous=h, rows=rows, skipped=skipped))
    h = run_wave(out, design, 1, plan_actions(design, rows, "first"), h)
    rows = list(evaluate(rows, design, out, 1))
    h = seal(out/"second.json", dict(previous=h, rows=rows))
    if current:
        from round_protocol import check_plan
        check_plan(design, rows)
    h = run_wave(out, design, 2, plan_actions(design, rows, "second"), h)
    rows = list(evaluate(rows, design, out, 2))
    with (out/"cases.jsonl").open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(encode(row)+"\n")
    baseline = None if training else ("layered" if c["split"] == "final" else BASELINES[design["round"]])
    report = dict(schema="fetch-two-round-batch-grade-v1", design=digest(out/"design.json"),
                  previous=h, cases=digest(out/"cases.jsonl"), sources=sources(),
                  split=c["split"], arm=c["arm"], skipped=skipped,
                  metrics=summarize(rows, design["modes"],
                                    None if baseline is None else {0: baseline, 38: baseline}))
    if current:
        from round_protocol import validate_metrics
        report["costs"] = validate_metrics(design, rows, report["metrics"])
    if training:
        report["selection"] = {str(n): select(rows, n) for n in (1, 2)}
        report["generation_rules"] = {str(n): generation_rule(
            rows, n, report["selection"][str(n)]["selected"]) for n in (1, 2)}
    write_json(out/"verification.json", report)
    print(c["split"], c["arm"], "graded", len(rows), flush=True)


def evaluate(rows, design, out, number):
    groups = {x["seed"]: [] for x in design["layouts"]}
    for row in rows:
        groups[row["seed"]].append(row)
    logs = [archive(out/f"wave{i}.jsonl.gz") for i in range(number+1)]
    for seed, blocks in zip(groups, zip(*logs, strict=True), strict=True):
        require(all(b["seed"] == seed for b in blocks), "layout mismatch")
        for row in groups[seed]:
            name = row["name"]
            base = blocks[0]["runs"][name]["none"]
            first = blocks[1]["runs"][name]
            second = blocks[2]["runs"].get(name, {}) if number == 2 else {}
            for action, trial in (first if number == 1 else second).items():
                audit_arm(trial, base, design["fixtures"][name], action)
            if number == 2:
                yield grade_row(row, base, first, second)
                continue
            records = {}
            for mode, action in row["first"].items():
                req = row["requests"][mode]
                if not req["review"]:
                    records[mode] = dict(action=None, path="legacy")
                    continue
                trial = first[action]
                require(trial["trace"][67]["stage"] == "release", "review did not reach release")
                receipt = dict(mm=sum(trial["trace"][66]["observation"][9:11])*500,
                               mismatch=any(v["observed"] != e["driver"] for e in trial["events"][:66]
                                            for v in e["reads"]))
                decision = follow(encode(row["input"]), THRESHOLD, req, encode(receipt), measure(trial))
                records[mode] = dict(receipt=receipt, action=decision, path="review")
            yield dict(row, records=records, second={m: v["action"] for m, v in records.items()})


def train(out):
    out.mkdir(parents=True, exist_ok=False)
    design = make_design("train", "train", [])
    design.update(modes=list(MODES), max_verifications=2, development=False)
    write_json(out/"design.json", design)
    write_json(out/"receipt.json", dict(design_sha256=digest(out/"design.json"), instances=120))
    collect(out, out, training=True)


def freeze(train, out):
    verification = read(train/"verification.json")
    if digest(train/"cases.jsonl") != verification["cases"]:
        raise ValueError("Changed training grades")
    for n in (1, 2):
        if not verification["selection"][str(n)]["improved"] or \
                not verification["generation_rules"][str(n)]["risky_cells"]:
            raise ValueError("A training gate failed; final stays closed")
    out.mkdir(parents=True, exist_ok=False)
    previous = [train.relative_to(HERE)]
    for n in (1, 2):
        rule = verification["generation_rules"][str(n)]
        for arm in ("targeted", "random"):
            design = make_design(f"r{n}", arm, previous, rule)
            design.update(modes=[BASELINES[n], rule["candidate"]], max_verifications=2,
                          development=False, round=n, selection=verification["selection"][str(n)])
            folder = out/f"r{n}-{arm}"
            folder.mkdir()
            write_json(folder/"design.json", design)
            write_json(folder/"receipt.json", dict(design_sha256=digest(folder/"design.json"), instances=80))
        previous.extend((out/f"r{n}-{arm}").relative_to(HERE) for arm in ("targeted", "random"))
    rule = verification["generation_rules"]["2"]
    design = make_design("final", "targeted", previous, rule)
    design.update(modes=["layered", rule["candidate"]], max_verifications=2,
                  development=False, round=2, selection=verification["selection"]["2"])
    folder = out/"final"
    folder.mkdir()
    write_json(folder/"design.json", design)
    write_json(folder/"receipt.json", dict(design_sha256=digest(folder/"design.json"), instances=80))
    print("Frozen four paired arms and one independent final batch", flush=True)


def compare(targeted, random, out):
    a, b = read(targeted/"verification.json"), read(random/"verification.json")
    da, db = read(targeted/"design.json"), read(random/"design.json")
    if "contract" in da or "contract" in db:
        from round_protocol import compare_round
        return compare_round(targeted, random, out)
    n, phase = da["round"], str(PRIMARY_PHASE[da["round"]])
    candidate, baseline = da["rule"]["candidate"], BASELINES[da["round"]]
    if a["arm"] != "targeted" or b["arm"] != "random" or db["round"] != n or \
            db["rule"]["candidate"] != candidate or da["modes"] != db["modes"] or \
            [x["start_id"] for x in da["layouts"]] != [x["start_id"] for x in db["layouts"]] or \
            any(x["name"] != y["name"] for x, y in zip(da["layouts"], db["layouts"]) if x["name"] == "clean"):
        raise ValueError("Mismatched arm comparison")
    ta, ra = a["metrics"][candidate][phase], b["metrics"][candidate][phase]
    losses = sum(a["metrics"][candidate][str(p)]["lost"] +
                 a["metrics"][candidate][str(p)]["original_lost"] for p in (0, 38))
    passed = ta["gained"] > ra["gained"] and ta["gained"] > 0 and losses == 0
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"comparison.json", dict(schema="fetch-two-round-comparison-v1", round=n,
               phase=int(phase), candidate=candidate, baseline=baseline,
               targeted=ta, random=ra, losses=losses, passed=passed,
               rule="Targeted gains strictly exceed random gains; positive targeted gain; zero losses",
               evidence=dict(targeted=digest(targeted/"verification.json"),
                             random=digest(random/"verification.json"))))
    print("Round", n, "comparison", passed, flush=True)


def release(comparisons, final, out):
    from round_release import release as decide
    return decide(comparisons, final, out)


def replay(source, out):
    design = read(source/"design.json")
    layouts = {x["seed"]: x for x in design["layouts"]}
    episodes = 0
    for number in range(3):
        path = source/f"wave{number}.jsonl.gz"
        if not path.exists():
            continue
        for row in archive(path):
            for name, runs in row["runs"].items():
                for action, trial in runs.items():
                    with gym.make(arm.ENV_ID, render_mode=None) as env:
                        fresh = simulate(env, layouts[row["seed"]], design["fixtures"][name], action)
                    if encode(fresh) != encode(trial):
                        raise ValueError("Physical replay diverged")
                    episodes += 1
                    if episodes % 50 == 0:
                        print(episodes, "physical branches replayed", flush=True)
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"verification.json", dict(schema="fetch-two-round-physical-replay-v1",
               source=digest(source/"verification.json"), episodes=episodes, exact=True,
               observations="Full traces, applied targets, contact ticks and gate decisions compared"))
    print("Exact physical replay", episodes, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--train", action="store_true")
    mode.add_argument("--collect", type=Path)
    mode.add_argument("--freeze", type=Path)
    mode.add_argument("--compare", type=Path)
    mode.add_argument("--release", action="store_true")
    mode.add_argument("--replay", type=Path)
    parser.add_argument("--random", type=Path)
    parser.add_argument("--r1-comparison", type=Path)
    parser.add_argument("--r2-comparison", type=Path)
    parser.add_argument("--final", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.train:
        train(args.out)
    elif args.collect:
        collect(args.collect, args.out)
    elif args.freeze:
        freeze(args.freeze, args.out)
    elif args.compare:
        compare(args.compare, args.random, args.out)
    elif args.release:
        release([args.r1_comparison, args.r2_comparison], args.final, args.out)
    else:
        replay(args.replay, args.out)
