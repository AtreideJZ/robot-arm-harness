"""Development only. Execute the same planner with empty, neutral and frozen route memory."""
import argparse
from datetime import datetime
import gzip
import json
from pathlib import Path

from audit_intervention import run
from audit_online import read
from audit_planner import verify_dispatch
from audit_routes import BUDGET, digest
from demo import write_json
from experience_data import frozen, online
from harness.dispatch import Planning
from harness.experience import load_memory
from harness.planner import GreedyPlanner


def greedy(layout):
    """Auxiliary comparison. Excluded from the three-arm attribution test."""
    plan = Planning(GreedyPlanner())
    r = run(layout["task"], layout["seed"], goal_xy=layout["goal_xy"], online=True,
            enforce=True, max_steps=BUDGET, planning=plan)
    verify_dispatch(r, plan.events)
    return dict(r, planning=plan.events)


def collect(protocol, candidate, out):
    layouts = frozen(protocol)["dev"]
    card = read(candidate/"candidate.json")
    design_id = digest(protocol/"protocol.json")
    if card["source"]["protocol_sha256"] != design_id:
        raise ValueError("Incompatible training split")
    modes = read(protocol/"protocol.json")["design"]["dev_modes"]
    memories = {mode: load_memory(candidate, mode) for mode in modes}
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/"manifest.json"
    write_json(manifest, dict(created=datetime.now().astimezone().isoformat(), protocol_sha256=design_id,
        candidate_sha256=digest(candidate/"candidate.json"), collector_sha256=digest(Path(__file__)),
        memory_ids={k:v.memory_id for k,v in memories.items()}, primary=modes, auxiliary="greedy",
        decision="development only, no promotion", layouts=layouts))
    raw = out/"raw.jsonl.gz"
    with gzip.open(raw, "xt", encoding="utf8", compresslevel=3) as log:
        for i, layout in enumerate(layouts, 1):
            runs = {mode:online(layout, bank) for mode, bank in memories.items()}
            runs["greedy"] = greedy(layout)
            log.write(json.dumps(dict(layout=layout, **runs), allow_nan=False)+"\n")
            if i % 8 == 0:
                print(i, "layouts", flush=True)
    write_json(out/"receipt.json", dict(manifest_sha256=digest(manifest), raw_sha256=digest(raw),
               layouts=len(layouts), primary_runs=3*len(layouts), auxiliary_runs=len(layouts)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("protocol", "candidate", "out"):
        p.add_argument("--"+flag, type=Path, required=True)
    args = p.parse_args()
    collect(args.protocol, args.candidate, args.out)
