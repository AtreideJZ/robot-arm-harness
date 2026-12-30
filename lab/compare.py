"""Build the offline paired player from the 2.4 archive. No policy runs here."""
import argparse
import base64
from datetime import datetime
import gzip
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from math import dist, isclose
from pathlib import Path

from PIL import Image

import arm
from camera import Scene, SAMPLES

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "compare.html.in"
SWEEP = HERE / "results/phase2-4-sweep"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_measurement(row, step, goal):
    # The UI uses block/error directly. Scene.play verifies the full observation.
    require(row["step"] == step and isclose(row["time_s"], step * .04)
            and row["goal"] == goal and row["block"] == row["observation"][3:6]
            and row["grip"] == row["observation"][:3]
            and isclose(row["error_m"], dist(row["block"], goal), abs_tol=1e-10),
            "Inconsistent physical readout")


def examples():
    """Select by experiment parameters. Line numbers are evidence, not selectors."""
    choices = {}
    for task, seed in arm.SEEDS.items():
        for name, budget, miss in (("first", 80, "first"), ("always", 80, "always"),
                                   ("short", 50, "first"), ("clean", 80, None)):
            choices[task, seed, "retry", budget, miss, None] = name
        choices[task, seed, "stop", 50, None, 27] = "drop"
    choices["hold", 29, "stop", 50, None, 22] = "drop"
    return choices


def validate_run(run, case, side):
    result = run["result"]
    trace, actions, checks = run["trace"], run["actions"], run["checks"]
    n = result["steps"]
    require((result["task"], result["seed"], result["max_steps"], result["dt"]) ==
            (case["task"], case["seed"], case["budget"], .04), "Different episode settings")
    require((n, result["success"], result["end_reason"]) ==
            tuple(case[f"{side}_{field}"] for field in ("steps", "success", "reason")),
            "Incorrect case summary")
    require(len(trace) == len(checks) == len(actions) + 1 == n + 1, "Incomplete episode")
    for i, (row, check) in enumerate(zip(trace, checks, strict=True)):
        validate_measurement(row, i, result["goal"])
        proof = check.get("retry_source", check["monitor"])
        require(i == check["env_step"] == proof["step"] == check["monitor"]["step"],
                "Misaligned observation")
        if i == n:
            require(check["executed_step"] is None and check["scheduler_stop"] == result["end_reason"],
                    "Action beyond final observation")
            continue
        action, nxt = actions[i], trace[i+1]
        require(action["before_step"] == i and i+1 == check["executed_step"] == action["step"]
                and action["stage"] == check["executed_stage"] == nxt["stage"]
                and action["applied_action"] == nxt["action"], "Mismatched applied action")
        if side == "b" or case["mode"] == "retry":
            require(check["gate"]["allow"], "Active gate bypassed")
    expected = [case["pulse"]] if case["pulse"] else []
    if case["miss"]:
        expected = list(range(12, 22))
        if case["miss"] == "always" and side == "b":
            expected.extend(range(33, 43))
    changed = [a for a in actions if a["requested_action"] != a["applied_action"]]
    require([a["step"] for a in changed] == expected and all(
        a["requested_action"][:3] == a["applied_action"][:3]
        and a["requested_action"][3] == -1 and a["applied_action"][3] == 1 for a in changed),
        "Fault fixture differs from recorded scenario")
    for j, decision in enumerate(run["decisions"], 1):
        t = decision["env_step"]
        require(0 <= t <= n and decision["decision_id"] == j
                and decision["remaining_steps"] == case["budget"] - t, "Bad decision clock")
        if decision["reason"] == "retry_empty":
            require(checks[t]["retry_source"] == decision["evidence"]
                    and checks[t]["monitor"]["attempt_id"] == decision["next_attempt"]
                    and checks[t]["executed_stage"] == "approach", "Bad retry handoff")
    last = run["decisions"][-1]
    require(last["env_step"] == n and last["reason"] == result["end_reason"], "Bad stop event")
    score = arm.evaluate(case["task"], trace, result["end_reason"])
    require(all(result[k] == v for k, v in score.items()), "Independent score mismatch")


def validate_pair(pair):
    case, a, b, tail = (pair[k] for k in ("case", "a", "b", "stationary_tail"))
    for side in ("a", "b"):
        validate_run(pair[side], case, side)
    pivot = case["equal_prefix_steps"]
    require(pivot == min(case["a_steps"], case["b_steps"])
            and a["trace"][:pivot+1] == b["trace"][:pivot+1]
            and a["actions"][:pivot] == b["actions"][:pivot], "Unmatched physical prefix")
    if case["pulse"] is None:
        require(not tail, "Unexpected follow-up")
        if case["miss"]:
            expected = ("retry_budget_insufficient" if case["budget"] == 50 else
                        "retry_exhausted" if case["miss"] == "always" else "plan_complete")
            require(pivot == 21 and case["a_reason"] == "lift_not_confirmed"
                    and case["b_reason"] == expected and case["b_success"] == (expected == "plan_complete")
                    and b["decisions"][1]["env_step"] == pivot
                    and b["decisions"][1]["evidence"]["verdict"] == "empty", "Unknown retry scenario")
        else:
            require(a["result"] == b["result"] and case["b_success"], "Normal control changed")
        return
    require(case["pulse"] == pivot == case["b_steps"] and case["b_reason"] == "gate_blocked"
            and b["decisions"][-1]["rejected_step"] == pivot+1
            and b["decisions"][-1]["blocked_stage"] == a["actions"][pivot]["stage"]
            and not b["checks"][-1]["gate"]["allow"], "Incorrect intervention boundary")
    require(len(tail) == case["a_steps"] - pivot > 0, "Wrong follow-up horizon")
    for i, row in enumerate(tail, pivot+1):
        validate_measurement(row, i, b["result"]["goal"])
        require(row["stage"] == "stationary"
                and row["action"] == [0, 0, 0, -1], "Invalid stationary probe")
    for rows, field in ((a["trace"][pivot:], "continued_table"), (tail, "stopped_table")):
        require(next((r["step"] for r in rows if r["table"]), None) == case[field],
                "Table contact event differs from evidence")


def select(sweep):
    choices = examples()
    selected = []
    with (sweep / "cases.jsonl").open(encoding="utf8") as cases, \
            gzip.open(sweep / "raw.jsonl.gz", "rt", encoding="utf8") as archive:
        for number, (index, line) in enumerate(zip(cases, archive, strict=True), 1):
            case = json.loads(index)
            key = tuple(case[k] for k in ("task", "seed", "mode", "budget", "miss", "pulse"))
            if key not in choices:
                continue
            pair = json.loads(line)
            require(case == pair["case"], f"Archive index mismatch on line {number}")
            validate_pair(pair)
            selected.append(dict(line=number, scenario=choices.pop(key), **pair))
    require(not choices, f"Missing examples: {choices}")
    return selected


def capture(sweep):
    selected = select(sweep)
    frames, seen = [], {}
    counts = []

    def render(result, trace):
        # Reproduce every episode, including the probe's prefix. Only after matching
        # the same reset and all applied actions may the displayed pixels be shared.
        ids = []
        key = sha256(json.dumps([result["seed"], result["task"], result["goal"]]).encode())
        with Scene(result, trace) as scene:
            for row, sub in scene.play():
                if sub not in (0, SAMPLES):
                    continue
                require(arm.contacts(scene.raw) == {k: row[k] for k in ("fingers", "table")},
                        "Replayed contact mismatch")
                key.update(json.dumps(row["action"]).encode())
                token = key.digest()
                if token not in seen:
                    image = Image.fromarray(scene._view(scene.closeup))
                    buf = BytesIO()
                    image.save(buf, format="WEBP", quality=88, method=3)
                    seen[token] = len(frames)
                    frames.append(base64.b64encode(buf.getvalue()).decode("ascii"))
                ids.append(seen[token])
        require(len(ids) == len(trace), "Expected one image per observation")
        return ids

    for pair in selected:
        line, case = pair["line"], pair["case"]
        print(f"Replaying row {line}: {pair['scenario']} / {case['task']} / {case['seed']}", flush=True)
        images = {}
        for side in ("a", "b"):
            run = pair[side]
            images[side] = render(run["result"], run["trace"])
        same = case["equal_prefix_steps"] + 1
        require(images["a"][:same] == images["b"][:same], "Visual prefix mismatch")
        if pair["stationary_tail"]:
            b = pair["b"]
            images["c"] = render(b["result"], b["trace"] + pair["stationary_tail"])
            require(images["c"][:same] == images["b"], "Probe prefix mismatch")
        pair["images"] = images
        counts.append(dict(line=line, prefix_steps=same-1,
                           steps={s: len(ids)-1 for s, ids in images.items()}))
    report = dict(created=datetime.now().astimezone().isoformat(), cases=counts,
                  replayed_observations=sum(n+1 for c in counts for n in c["steps"].values()),
                  unique_frames=len(frames), absolute_tolerance=1e-8,
                  verified=["observations_25d", "desired_goal", "fingers", "table", "score",
                            "applied_actions", "shared_prefix", "stop_boundary"],
                  versions={k: version(k) for k in ("gymnasium", "gymnasium-robotics", "mujoco", "pillow")},
                  input_sha256={f: digest(sweep / f) for f in ("cases.jsonl", "raw.jsonl.gz", "manifest.json")})
    return dict(pairs=selected, frames=frames, source=sweep.name), report


def pack(data, report, out):
    template = TEMPLATE.read_text(encoding="utf8")
    require(template.count("@ARCHIVE@") == template.count("@SCRIPT@") == 1, "Invalid template")
    template = template.replace("@SCRIPT@", (HERE / "compare.js").read_text(encoding="utf8"))
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    html = template.replace("@ARCHIVE@", payload.replace("<", r"\u003c"))
    out.mkdir(parents=True, exist_ok=False)
    path = out / "replay.html"
    path.write_text(html, encoding="utf8")
    report = dict(report, html_sha256=digest(path),
                  source_sha256={f: digest(HERE / f) for f in
                                 ("arm.py", "camera.py", "compare.py", TEMPLATE.name, "compare.js", "uv.lock")})
    (out / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(f"{path.resolve()} | {report['replayed_observations']} observations verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sweep", type=Path, default=SWEEP)
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"Refusing to overwrite: {args.out}")
    pack(*capture(args.sweep), args.out)
