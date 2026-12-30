"""3.7 replay every applied action in a fresh simulator and require exact traces."""
import argparse
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from capability_baseline import frozen
from demo import write_json
from harness.fetch import open_fetch


def replay(layout, run):
    actions = []
    with open_fetch(layout["task"], layout["seed"], goal_xy=layout["goal_xy"],
                    max_steps=80, events=actions) as sim:
        for row in run["trace"][1:]:
            sim.step(row["stage"], row["action"], target_id=row.get("target_id"))
    _, trace = sim.result(run["result"]["end_reason"])
    if trace != run["trace"] or actions != run["actions"]:
        raise ValueError("Fresh physical replay differs from the recorded episode")
    return len(trace)


def replay_batch(protocol, source, out):
    frozen(protocol)
    manifest = read(source/"manifest.json")
    receipt = read(source/"receipt.json")
    raw = source/"raw.jsonl.gz"
    if (receipt["manifest_sha256"] != digest(source/"manifest.json")
            or receipt["raw_sha256"] != digest(raw)):
        raise ValueError("Changed source archive")
    rows = list(records(raw))
    if len(rows) != receipt["instances"]+receipt["repeats"]:
        raise ValueError("Missing episodes")
    observations = 0
    for i, row in enumerate(rows, 1):
        observations += replay(row["layout"], row["run"])
        if i % 16 == 0:
            print(i, "episodes replayed", flush=True)
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"verification.json", dict(schema="fetch-capability-physical-replay-v1",
               design_sha256=digest(protocol/"design.json"), raw_sha256=digest(raw),
               script_sha256=digest(Path(__file__)), instances=receipt["instances"],
               repeats=receipt["repeats"], episodes=len(rows), observations=observations,
               exact=True, manifest_sha256=digest(source/"manifest.json")))
    print("Exact physical replay:", len(rows), "episodes,", observations, "observations", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    replay_batch(args.protocol, args.source, args.out)
