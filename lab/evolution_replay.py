"""3.8 replay every current and candidate action in a fresh simulator."""
import argparse
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from capability_replay import replay
from demo import write_json


def replay_batch(source, out):
    manifest = read(source/"manifest.json")
    receipt = read(source/"receipt.json")
    raw = source/"raw.jsonl.gz"
    if receipt["manifest_sha256"] != digest(source/"manifest.json") \
            or receipt["raw_sha256"] != digest(raw):
        raise ValueError("Changed paired archive")
    observations = episodes = 0
    for row in records(raw):
        for mode in ("current", "candidate"):
            observations += replay(row["layout"], row["runs"][mode])
            episodes += 1
        if episodes % 20 == 0:
            print(episodes, "episodes replayed", flush=True)
    if episodes != receipt["runs"]:
        raise ValueError("Missing paired episodes")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"verification.json", dict(schema="fetch-monitor-paired-replay-v1",
               split=manifest["split"], raw_sha256=digest(raw), script_sha256=digest(Path(__file__)),
               instances=receipt["instances"], episodes=episodes,
               observations=observations, exact=True))
    print("Exact replay", episodes, "episodes", observations, "observations", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    replay_batch(args.source, args.out)
