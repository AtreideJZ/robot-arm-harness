"""Physically replay both routes per layout, sharing images only for verified equal motion."""
import argparse
import gzip
import json
from pathlib import Path

import arm
from audit_online import read, records
from audit_routes import digest
from camera import SAMPLES
from demo import HERE, write_json
from review_routes import RouteScene, pack
from run_revision import CONDITIONS, PLANNERS


class RevisionScene(RouteScene):
    height, width, quality = 256, 384, 70


def render(rec, frames, prior=None):
    rows = []
    with RevisionScene(rec["result"], rec["trace"]) as scene:
        for row, sub in scene.play():
            if sub not in (0, SAMPLES):
                continue
            s = row["step"]
            if (s != len(rows) or arm.contacts(scene.raw) != {k: row[k] for k in ("fingers", "table")}
                    or (s and rec["actions"][s-1]["applied_action"] != row["action"])):
                raise AssertionError("Replay diverged")
            if prior and s <= 21:
                frame = prior[s]["frame"]
            else:
                frame = len(frames)
                frames.append(scene.frame())
            rows.append(dict(frame=frame, stage=row["stage"], block=row["block"][:2],
                             target=row.get("target_id"), drift=rec["checks"][s]["monitor"]["drift_m"]))
    return rows


def capture(source, out):
    receipt = read(source/"receipt.json")
    if (digest(source/"raw.jsonl.gz") != receipt["raw_sha256"]
            or digest(source/"manifest.json") != receipt["manifest_sha256"]):
        raise ValueError("Unverified source")
    out.mkdir(parents=True, exist_ok=False)
    frames, examples = [], []
    replayed = covered = 0
    archive = records(source/"raw.jsonl.gz")
    for layout in read(source/"manifest.json")["layouts"]:
        routes, branches = {}, {}
        for name in PLANNERS:
            group = next(archive)
            if group["layout"] != layout or group["planner"] != name:
                raise ValueError("Input sequence changed")
            branches[name] = {}
            for condition in CONDITIONS:
                r = group["runs"][condition]
                order = r["result"]["route"]["order"]
                other = routes.setdefault(order, r)
                if any(other[k] != r[k] for k in ("actions", "trace")):
                    raise AssertionError("Cannot share frames for different runs")
                first = next(e for e in r["planning"] if e["first_executed_step"] == 22)
                branches[name][condition] = dict(
                    proposed=r["planning"][1]["decision"]["target"], order=order,
                    issued=first["issued_version"], action=r["actions"][21]["applied_action"],
                    withdrawn=r["planning"][1].get("withdrawal"), success=r["result"]["success"],
                    reason=r["checks"][-1]["gate"], steps=r["result"]["steps"])
                covered += len(r["trace"])
        if (routes["AB"]["trace"][:22] != routes["BA"]["trace"][:22]
                or routes["AB"]["actions"][:21] != routes["BA"]["actions"][:21]):
            raise AssertionError("Mismatched lift")
        ab = render(routes["AB"], frames)
        ba = render(routes["BA"], frames, ab)
        replayed += len(ab)+len(ba)
        examples.append(dict(layout=layout, goal=routes["AB"]["trace"][0]["goal"][:2],
                             branches=branches, AB=ab, BA=ba))
        if len(examples) % 8 == 0:
            print(len(examples), "layouts,", len(frames), "frames", flush=True)
    if next(archive, None) or len(examples) != receipt["layouts"]:
        raise ValueError("Unexpected archive size")
    with gzip.open(out/"frames.json.gz", "xt", encoding="utf8", compresslevel=1) as file:
        json.dump(dict(examples=examples, frames=frames), file, allow_nan=False, separators=(",", ":"))
    write_json(out/"verification.json", dict(
        layouts=len(examples), runs=receipt["runs"], physical_replays=len(examples)*2,
        replayed_observations=replayed, observations_with_duplicates=covered, unique_frames=len(frames),
        checked=["observation_25d", "goal", "contacts", "applied_action", "shared_trace", "prefix"],
        atol=1e-8, raw_sha256=receipt["raw_sha256"], renderer_sha256=digest(Path(__file__)),
        scene_sha256=digest(HERE/"review_routes.py"), cache_sha256=digest(out/"frames.json.gz")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--pack", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.capture:
        capture(args.capture, args.out)
    else:
        pack(args.pack, args.out, HERE/"revision.html.in")
