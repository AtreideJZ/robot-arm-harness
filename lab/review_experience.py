"""Compact development replay. Only reuse frames for identical recorded motion."""
import argparse
import gzip
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from demo import HERE, write_json
from review_revision import render
from review_routes import pack


def capture(dev, out):
    manifest, receipt = read(dev/"manifest.json"), read(dev/"receipt.json")
    if (digest(dev/"raw.jsonl.gz") != receipt["raw_sha256"]
            or digest(dev/"manifest.json") != receipt["manifest_sha256"]):
        raise ValueError("Changed development batch")
    out.mkdir(parents=True, exist_ok=False)
    examples, frames = [], []
    replayed = total = unique = 0
    for layout, row in zip(manifest["layouts"], records(dev/"raw.jsonl.gz"), strict=True):
        if layout != row["layout"]:
            raise ValueError("Unexpected example")
        routes, branches = {}, {}
        for key in (*manifest["primary"], manifest["auxiliary"]):
            run = row[key]
            result, event = run["result"], run["planning"][1]
            order = result["route"]["order"]
            shared = routes.setdefault(order, run)
            for field, n in (("trace",22), ("actions",21)):
                if shared[field] != run[field] or row["empty"][field][:n] != run[field][:n]:
                    raise AssertionError("Different physics for shared frames")
            branches[key] = dict(order=order, steps=result["steps"], success=result["success"],
                                 end=run["checks"][-1]["gate"], retrieval=event.get("retrieval"),
                                 hint=event["context"].get("hint"), action=run["actions"][21]["applied_action"],
                                 path=result["route"]["carry_xy_m"])
            total += len(run["trace"])
        motion = {}
        for order, run in routes.items():
            motion[order] = render(run, frames, next(iter(motion.values()), None))
            replayed += len(motion[order])
            unique += 1
        examples.append(dict(layout=layout, branches=branches, motion=motion))
        if len(examples)%10 == 0:
            print(len(examples), "layouts", len(frames), "frames", flush=True)
    with gzip.open(out/"frames.json.gz","xt",encoding="utf8",compresslevel=1) as f:
        json.dump(dict(examples=examples, frames=frames), f, separators=(",",":"), allow_nan=False)
    write_json(out/"verification.json", dict(layouts=len(examples), physical_replays=unique,
               replayed_observations=replayed, observations_with_duplicates=total, frames=len(frames),
               checked=["observation_25d","goal","contacts","applied_action","shared_trace","prefix"],
               atol=1e-8, raw_sha256=receipt["raw_sha256"], cache_sha256=digest(out/"frames.json.gz"),
               sources={p.name:digest(p) for p in (Path(__file__), HERE/"review_revision.py",
                                                  HERE/"review_routes.py", HERE/"camera.py")}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--pack", type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    if args.capture:
        capture(args.capture, args.out)
    else:
        pack(args.pack, args.out, HERE/"experience.html.in")
