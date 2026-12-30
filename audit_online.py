"""Run independent fixed-order controls after collecting online route selections."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from audit_routes import digest, measure
from demo import HERE, write_json
from harness.checkpoints import ORDERS
from run_online import config, layouts

MATCH = ("trace", "actions", "checks", "decisions", "result")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def records(path):
    with gzip.open(path, "rt", encoding="utf8") as stream:
        yield from map(json.loads, stream)


def sealed(source):
    receipt = read(source/"receipt.json")
    manifest = read(source/"manifest.json")
    if (receipt["raw_sha256"] != digest(source/"raw.jsonl.gz")
            or receipt["manifest_sha256"] != digest(source/"manifest.json")
            or config() != manifest["protocol"] or manifest["inputs"] != layouts()
            or receipt["layouts"] != len(manifest["inputs"])
            or receipt["runs"] != 2 * receipt["layouts"]):
        raise ValueError("Online batch, inputs or protocol changed")
    return receipt, manifest["inputs"]


def old_batch(name):
    folder = HERE/"results"/name
    path = folder/"raw.jsonl.gz"
    if digest(path) != read(folder/"verification.json")["raw_sha256"]:
        raise ValueError("Frozen reference archive changed")
    return path


def compare_run(run, control):
    for key in MATCH:
        if run[key] != control[key]:
            raise AssertionError(f"Mismatch with assigned-order control in {key}")


def controls(source, out):
    """Run both fixed orders only after the complete online log has been sealed."""
    receipt, inputs = sealed(source)
    out.mkdir(parents=True, exist_ok=False)
    archive = out/"fixed.jsonl.gz"
    with gzip.open(archive, "xt", encoding="utf8") as file:
        for layout in inputs:
            if layout["goal_xy"] is None:
                pair = {order: measure(**layout, order=order) for order in ORDERS}
                file.write(json.dumps(dict(input=layout, **pair), allow_nan=False) + "\n")
    counts, hashes = Counter(), {}
    for name in ("phase3-1-sweep", "phase3-2-1-sweep"):
        path = old_batch(name)
        hashes[name] = digest(path)
        for pair in records(path):
            case = pair["case"]
            for order in ORDERS:
                run = measure(case["task"], case["seed"], order, goal_xy=case.get("goal"))
                compare_run(json.loads(json.dumps(run)), pair[order])
                counts[name] += 1
        print(name, counts[name], "regressions passed", flush=True)
    write_json(out/"verification.json", dict(online=receipt, regression=counts, matched=MATCH,
               sources=hashes, fixed_sha256=digest(archive), script_sha256=digest(Path(__file__))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    controls(args.source, args.out)
