"""Collect the three preassigned precedence conditions. Never load reference outcomes here."""
import argparse
from datetime import datetime
import gzip
import json
from pathlib import Path

from audit_intervention import run
from audit_routes import BUDGET, digest
from demo import HERE, write_json
from harness.dispatch import Planning
from probe_lift_choice import select
from run_online import PLANNERS, config, layouts

CONDITIONS = {"unchanged": None, "A_last": "A", "B_last": "B"}


def inputs():
    main = [dict(group="designed" if x["goal_xy"] else "natural", **x) for x in layouts()]
    diagnostics = [dict(group="diagnostic", task=x["task"], seed=x["seed"], goal_xy=None)
                   for x in select()]
    return main + diagnostics


def protocol():
    data = config()
    for path in (Path(__file__), HERE/"probe_lift_choice.py"):
        data["sha256"][path.name] = digest(path)
    data.update(conditions=CONDITIONS, trigger="first_signed_carry_before_cursor",
                event_schema="fetch-order-update-v1", require_reconfirmation=True,
                allow_repair=False, timeout_s=Planning.timeout_s)
    return data


def episode(layout, name, visit_last):
    plan = Planning(PLANNERS[name]())
    rec = run(layout["task"], layout["seed"], goal_xy=layout["goal_xy"], enforce=True,
              online=True, planning=plan, max_steps=BUDGET, visit_last=visit_last)
    return dict(rec, planning=plan.events)


def collect(out):
    cases = inputs()
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/"manifest.json"
    write_json(manifest, dict(created=datetime.now().astimezone().isoformat(),
                              protocol=protocol(), layouts=cases))
    archive = out/"raw.jsonl.gz"
    with gzip.open(archive, "xt", encoding="utf8", compresslevel=3) as stream:
        for index, layout in enumerate(cases, 1):
            for name in PLANNERS:
                runs = {key: episode(layout, name, last) for key, last in CONDITIONS.items()}
                stream.write(json.dumps(dict(layout=layout, planner=name, runs=runs), allow_nan=False)+"\n")
            if index % 8 == 0:
                print(index, "layouts complete", flush=True)
    write_json(out/"receipt.json", dict(layouts=len(cases), runs=len(cases)*len(PLANNERS)*len(CONDITIONS),
               manifest_sha256=digest(manifest), raw_sha256=digest(archive)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    collect(parser.parse_args().out)
