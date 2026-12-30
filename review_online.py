"""Replay and verify every selected trajectory. Share images only for identical prefixes."""
import argparse
import gzip
import json
from pathlib import Path

import arm
from audit_online import records, sealed
from audit_routes import digest
from camera import SAMPLES
from demo import HERE, write_json
from review_routes import RouteScene, pack
from run_online import PLANNERS


class CompactScene(RouteScene):
    height, width, quality = 288, 432, 72


def capture(source, out):
    receipt, inputs = sealed(source)
    out.mkdir(parents=True, exist_ok=False)
    frames, pairs = [], []
    observations = 0
    for layout, pair in zip(inputs, records(source/"raw.jsonl.gz"), strict=True):
        if pair["input"] != layout:
            raise ValueError("Mismatch in reset layout")
        example = dict(layout=layout)
        for name in PLANNERS:
            run = pair[name]
            result, trace = run["result"], run["trace"]
            if not result["success"]:
                raise ValueError("Replay requires completed episodes")
            rows = []
            same_prefix = name == "global"
            with CompactScene(result, trace) as scene:
                for row, sub in scene.play():
                    if sub not in (0, SAMPLES):
                        continue
                    step = row["step"]
                    if (arm.contacts(scene.raw) != {k: row[k] for k in ("fingers", "table")}
                            or row["block"] != row["observation"][3:6] or step != len(rows)
                            or (step and run["actions"][step-1]["applied_action"] != row["action"])):
                        raise ValueError("Replay diverged")
                    same_prefix = same_prefix and row == pair["greedy"]["trace"][step]
                    if same_prefix:
                        frame = example["greedy"]["rows"][step]["frame"]
                    else:
                        frame = len(frames)
                        frames.append(scene.frame())
                    rows.append(dict(frame=frame, block=row["block"], stage=row["stage"],
                                     target=row.get("target_id"), fingers=row["fingers"],
                                     table=row["table"], verdict=run["checks"][step]["monitor"]["verdict"]))
            observations += len(rows)
            decision = run["planning"][1]
            example[name] = dict(rows=rows, order=result["route"]["order"],
                                 path_m=result["route"]["carry_xy_m"],
                                 estimates=decision["proposal"]["estimates_m"],
                                 first_step=decision["first_executed_step"])
        example.update(goal=result["goal"], points=dict(result["route"]["checkpoints"]))
        pairs.append(example)
        if len(pairs) % 8 == 0:
            print(len(pairs), "pairs", observations, "observations", len(frames), "frames", flush=True)
    with gzip.open(out/"frames.json.gz", "xt", encoding="utf8", compresslevel=1) as file:
        json.dump(dict(pairs=pairs, frames=frames), file, allow_nan=False, separators=(",", ":"))
    write_json(out/"verification.json", dict(
        observations=observations, unique_frames=len(frames), pairs=len(pairs),
        verified=["observation_25d", "goal", "block", "contacts", "applied_action"],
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
        pack(args.pack, args.out, HERE/"online.html.in")
