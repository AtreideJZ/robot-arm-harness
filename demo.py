"""Run the two fixed Fetch demonstrations. Every invocation has its own directory."""
import argparse
from datetime import datetime
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys

import arm

HERE = Path(__file__).resolve().parent


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def write_jsonl(path, rows):
    with path.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--engine", choices=["legacy", "harness", "scheduler"], default="legacy",
                   help="Original controller (default), fixed-plan harness or skill scheduler")
    p.add_argument("--planner", choices=["rules", "greedy", "global"],
                   help="Use the replaceable planner with --engine scheduler --enforce")
    p.add_argument("--order", choices=("AB", "BA"),
                   help="Force two checkpoint visits with --planner rules (use --max-steps 80)")
    p.add_argument("--visit-last", choices=("A", "B"),
                   help="After an online plan is issued, require this checkpoint second, before goal")
    p.add_argument("--route-memory", type=Path,
                   help="Opt in to a frozen candidate directory with --planner global")
    p.add_argument("--goal-xy", type=float, metavar=("X", "Y"), nargs=2,
                   help="Set the checkpoint task's final XY at reset in metres, keeping the seed height")
    p.add_argument("--task", choices=["both", *arm.SEEDS], default="both")
    p.add_argument("--seed", type=int, help="Override a single task's seed")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--shadow", action="store_true", help="Log gate advice without intervention")
    mode.add_argument("--enforce", action="store_true", help="Stop before a denied action")
    p.add_argument("--retry-once", action="store_true", help="Allow one confirmed empty-pick retry")
    p.add_argument("--max-steps", type=int, choices=(50, 80), default=50)
    fault = p.add_mutually_exclusive_group()
    fault.add_argument("--drop-step", type=int, metavar="22..34",
                       help="Test only: open the gripper for one Carry action")
    fault.add_argument("--miss", choices=("first", "always"),
                       help="Test only: keep open during grasp and lift for the first or every Pick")
    p.add_argument("--video", action="store_true", help="Record a slow H.264 replay with two cameras")
    p.add_argument("--out", type=Path, help="New directory (default: results/run_TIMESTAMP)")
    args = p.parse_args()
    online = args.planner in ("greedy", "global")
    memory = None
    if args.route_memory is not None:
        if args.planner != "global":
            p.error("--route-memory requires --planner global")
        from harness.experience import load_memory
        try:
            memory = load_memory(args.route_memory)
        except (OSError, ValueError, KeyError, TypeError) as err:
            p.error(f"Cannot use route memory: {err}")
    if args.visit_last and not online:
        p.error("--visit-last requires --planner greedy or global")
    if args.goal_xy is not None and not (args.order or online):
        p.error("--goal-xy requires --order or an online checkpoint planner")
    if args.goal_xy is not None:
        from math import isfinite
        if not all(map(isfinite, args.goal_xy)):
            p.error("Expected finite target coordinates")
    if args.planner and (args.engine != "scheduler" or not args.enforce):
        p.error("--planner requires --engine scheduler --enforce")
    if online and (args.order or args.miss or args.retry_once or args.drop_step is not None):
        p.error("Online planners choose the order and do not support retries or fault fixtures")
    if args.order and (args.planner != "rules" or args.miss or args.retry_once or args.drop_step is not None):
        p.error("--order requires --planner rules with no retries or fault fixtures")
    if args.engine != "scheduler" and (args.shadow or args.enforce or args.miss
                                       or args.drop_step is not None or args.max_steps != 50):
        p.error("Gate modes, fault fixtures and extended budgets require --engine scheduler")
    if args.retry_once and not args.enforce:
        p.error("--retry-once requires --enforce")
    if args.drop_step is not None and not 22 <= args.drop_step <= 34:
        p.error("--drop-step must be a Carry step (22..34)")
    if args.seed is not None and (args.task == "both" or args.seed < 0):
        p.error("--seed requires a single task and a non-negative integer")
    start = datetime.now().astimezone()
    folder = args.out or HERE / "results" / start.strftime("run_%Y%m%d_%H%M%S_%f")
    if folder.exists():
        p.error(f"Refusing to overwrite: {folder}")
    tasks = arm.SEEDS if args.task == "both" else [args.task]
    folder.mkdir(parents=True)
    sources = ["arm.py", "demo.py", "camera.py", "movie.py", "uv.lock"]
    if args.engine != "legacy":
        sources.extend(path.relative_to(HERE).as_posix()
                       for path in sorted((HERE / "harness").glob("*.py")))
    manifest = dict(start=start.isoformat(), env=arm.ENV_ID, policy="scripted_state_feedback",
                    engine=args.engine, max_steps={}, max_retries=int(args.retry_once), fault="none",
                    python=sys.version.split()[0], cli=sys.argv[1:],
                    seeds={k: arm.SEEDS[k] if args.seed is None else args.seed for k in tasks},
                    versions={k: version(k) for k in ["gymnasium", "gymnasium-robotics", "mujoco",
                                                        "numpy", "pillow", "imageio-ffmpeg"]},
                    sha256={k: sha256((HERE/k).read_bytes()).hexdigest() for k in sources})
    if args.shadow or args.enforce:
        from dataclasses import asdict
        from harness.checks import Limits
        manifest["checks"] = dict(mode="enforce" if args.enforce else "shadow",
                                  limits=asdict(Limits()))
    if args.planner:
        from harness.dispatch import Planning
        from harness.planner import FixedOrderPlanner, GlobalPlanner, GreedyPlanner, RulePlanner
        planners = {"rules": RulePlanner, "greedy": GreedyPlanner, "global": GlobalPlanner}
        planner = FixedOrderPlanner(args.order) if args.order else planners[args.planner]()
        manifest["planner"] = dict(name=args.planner, version=planner.version,
                                   allow_revision=False, timeout_s=Planning.timeout_s)
        if memory is not None:
            manifest["planner"]["memory"] = asdict(memory)
        if args.order or online:
            from harness.checkpoints import POINTS, RADIUS_M
            manifest["route"] = dict(order=args.order, points_xy_m=POINTS,
                                     radius_m=RADIUS_M, last_samples=2)
            if online:
                manifest["route"].update(select_at="confirmed_lift", estimates_order=["AB", "BA"],
                                         metric="first_xy" if args.planner == "greedy" else "total_xy",
                                         tie_tolerance_m=1e-9, tie_order="AB")
                if args.visit_last:
                    manifest["route"]["update"] = dict(visit_last=args.visit_last,
                        trigger="after_first_route_issued_before_cursor", require_new_version=True)
            if args.goal_xy is not None:
                manifest["route"]["goal_xy_m"] = args.goal_xy
    if args.miss:
        manifest["fault"] = dict(type="open_during_pick", attempts=args.miss,
                                 stages=["grasp", "lift"])
    if args.drop_step is not None:
        manifest["fault"] = dict(type="open_once_during_carry", step=args.drop_step)
    write_json(folder/"manifest.json", manifest)
    runs = []
    for task in tasks:
        seed = manifest["seeds"][task]
        try:
            events = []
            if args.engine == "scheduler":
                from harness import loop
                decisions = []
                checks = [] if args.shadow or args.enforce else None
                planning = Planning(planner, memory=memory) if args.planner else None
                result, trace = loop.run(task, seed, events=events, decisions=decisions,
                                         checks=checks, drop_step=args.drop_step, miss=args.miss,
                                         enforce=args.enforce, retry_once=args.retry_once,
                                         max_steps=args.max_steps, planning=planning, order=args.order,
                                         goal_xy=args.goal_xy, online=online, visit_last=args.visit_last)
                write_jsonl(folder/f"{task}.decisions.jsonl", decisions)
                if planning is not None:
                    write_jsonl(folder/f"{task}.planning.jsonl", planning.events)
                    for event in planning.events:
                        source = event["context"]["state"]["obs"]["step"]
                        outcome = event["rejection"] or event["decision"]["reason"]
                        if event["decision"]["target"]:
                            outcome += " -> " + event["decision"]["target"]
                        if "withdrawal" in event:
                            outcome += f" | v{event['issued_version']} withdrawn, visit {args.visit_last} last"
                        elif "update" in event["context"] and event["issued_version"] is not None:
                            outcome += f" | v{event['issued_version']} under new constraint"
                        if online and event["proposal"] and "estimates_m" in event["proposal"]:
                            ab, ba = event["proposal"]["estimates_m"]
                            outcome += f" | {manifest['route']['metric']} AB {ab*100:.2f} BA {ba*100:.2f} cm"
                        if memory is not None and event["context"]["state"]["completed"] == "Pick":
                            outcome += f" | memory {event['retrieval']['reason']}"
                        print(f"{task} at {source} | {outcome} | "
                              f"first action {event['first_executed_step'] or '-'}")
                if checks is not None:
                    write_jsonl(folder/f"{task}.checks.jsonl", checks)
                    blocked = next((r for r in checks if r["gate"] and not r["gate"]["allow"]), None)
                    lost = next((r["env_step"] for r in checks if r["monitor"]["verdict"] == "lost"), None)
                    print(f"{task} {manifest['checks']['mode']} | first stage denial after step "
                          f"{blocked['env_step'] if blocked else '-'} | first loss {lost or '-'} | "
                          f"attempts {decisions[-1]['attempt_id']} | {result['end_reason']}")
            elif args.engine == "harness":
                from harness import runner
                result, trace = runner.run(task, seed, events=events)
            else:
                result, trace = arm.run(task, seed)
            if args.engine != "legacy":
                write_jsonl(folder/f"{task}.actions.jsonl", events)
        except ValueError as err:
            p.error(str(err))
        runs.append((result, trace))
        manifest["max_steps"][task] = result["max_steps"]
        write_jsonl(folder/f"{task}.jsonl", trace)
        write_json(folder/"manifest.json", manifest)
        if args.order or online:
            route = result["route"]
            distance = route["carry_xy_m"]
            print(f"{task} {route['order'] or 'undecided'} | {route['carry_steps']} carry steps | "
                  + (f"block path {distance*100:.2f} cm" if distance is not None else "incomplete"))
        print(f"{task} {'PASS' if result['success'] else 'FAIL'} | {result['steps']} steps | "
              f"peak lift {result['max_lift_m']*100:.1f} cm | "
              f"final error {result['final_error_m']*1000:.2f} mm", flush=True)
    write_json(folder/"summary.json", [r for r, _ in runs])
    print(folder.resolve(), flush=True)
    if args.video:
        from movie import encode
        chapters = encode(folder, runs)
        write_json(folder/"video.json", chapters)
        print((folder/"replay.mp4").resolve())
    return 0 if all(r["success"] for r, _ in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
