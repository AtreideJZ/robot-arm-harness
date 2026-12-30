"""Proof of full physical replay and independently simulated pre-injection histories."""
from concurrent.futures import ProcessPoolExecutor
import json
import gymnasium as gym
import arm
from audit_online import read
from blind_data import archive, encode, require, sha, write
from round_plant import simulate
import round_experiment as engine


def replay(job):
    layout, fixture, blocks = job
    name = layout["name"]
    count = 0
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        if fixture:
            clean = simulate(env, layout, {}, "none")
            original = blocks[0]["runs"][name]["none"]
            end = fixture["step"]
            ticks = (end-61)*20 + fixture["at"]//2
            require(original["trace"][:end] == clean["trace"][:end]
                    and original["events"][:end-1] == clean["events"][:end-1]
                    and original["ticks"][:ticks] == clean["ticks"][:ticks],
                    "Diverged before injection")
        for block in blocks:
            for action, trial in block["runs"].get(name, {}).items():
                fresh = simulate(env, layout, fixture, action)
                require(encode(fresh) == encode(trial), "Replay mismatch")
                count += 1
    return count, int(bool(fixture))


def audit(folder):
    d = read(folder/"design.json")
    v = read(folder/"verification.json")
    grade = sha(folder/"verification.json")
    first, skipped = engine.initial_rows(d, folder)
    require(not skipped, "Missing exposure")
    for r in first:
        snapshot = encode(r["input"])
        r["mm"] = engine.position(snapshot)
        r["requests"] = {m: engine.request(snapshot, engine.THRESHOLD, m, r["phase"]) for m in d["modes"]}
        r["first"] = {m:a["first"] for m,a in r["requests"].items()}
    second = list(engine.evaluate(first, d, folder, 1))
    cases = [json.loads(x) for x in (folder/"cases.jsonl").read_bytes().splitlines()]
    require(encode(cases) == encode(list(engine.evaluate(second, d, folder, 2))), "Raw grade mismatch")
    requests = [{str(x["seed"]): {x["name"]: ["none"]} for x in d["layouts"]},
                engine.plan_actions(d, first, "first"), engine.plan_actions(d, second, "second")]
    files = {}
    def checked(name):
        files[name] = sha(folder/name)
        return files[name]
    require(read(folder/"receipt.json") == dict(design_sha256=v["design"], instances=80), "Wrong receipt")
    previous = checked("receipt.json")
    logs = []
    total = 0
    for i, req in enumerate(requests):
        if i:
            step = ("first" if i == 1 else "second")+".json"
            expected = dict(previous=previous, rows=first if i == 1 else second)
            if i == 1:
                expected["skipped"] = []
            require(encode(read(folder/step)) == encode(expected), "Transcript mismatch")
            previous = checked(step)
        plan, log, receipt = f"wave{i}.json", f"wave{i}.jsonl.gz", f"wave{i}-receipt.json"
        count = sum(len(a) for g in req.values() for a in g.values())
        total += count
        require(read(folder/plan) == dict(previous=previous, requests=req), "Wrong planned actions")
        require(read(folder/receipt) == dict(plan=checked(plan), raw=checked(log), count=count),
                "Wave receipt mismatch")
        previous = checked(receipt)
        logs.append(archive(folder/log))
    require(previous == v["previous"] and total == v["costs"]["physical"], "Unaccounted run")
    def jobs():
        for layout, *blocks in zip(d["layouts"], *logs, strict=True):
            for block, req in zip(blocks, requests):
                require(block["seed"] == layout["seed"] and
                        {k:sorted(actions) for k, actions in block["runs"].items()}
                        == req[str(layout["seed"])], "Wrong raw actions")
            yield layout, d["fixtures"][layout["name"]], blocks
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(replay, jobs()))
    episodes, prefixes = map(sum, zip(*results))
    require(episodes == total and prefixes == 40 and grade == sha(folder/"verification.json"), "Incomplete audit")
    write(folder/"audit.json", dict(grade=grade, episodes=episodes, prefix_checks=prefixes,
                                    exact=True, files=files))
    print(folder.name, "replayed", episodes, "independent clean prefixes", prefixes, flush=True)
