"""Dual-lane synchronized replay for Robot Arm Harness v1.0 (3.9 final pair)."""
import argparse
from datetime import datetime
import gzip
from hashlib import sha256
from importlib.metadata import version
import json
from math import dist, isclose
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import arm
from audit_routes import digest
from camera import SAMPLES
from evolution_grade import run_metrics
from evolution_monitor import execute_layout, name as monitor_name, physical, warning as monitor_warning
from grade_holdout import public
from harness.checks import Limits
from lower_shadow import components
from review_routes import RouteScene

PAIR_SEEDS = (9800275, 9800037)
SCHEMA = "robot-arm-harness-pair-replay-v1"
LIVE_RUNS_SCHEMA = "robot-arm-harness-pair-live-runs-v1"
VERIFICATION_SCHEMA = "robot-arm-harness-pair-verification-v1"
CORE_FIELDS = ("result", "trace", "actions", "decisions", "checks")
TEMPLATE = HERE / "pair_player.html.in"
SCRIPT = HERE / "pair_player.js"

SOURCES = {
    "design": ROOT / "results/phase3-9-final-design/design.json",
    "candidate": ROOT / "results/phase3-9-final-design/candidate.json",
    "rule": ROOT / "results/phase3-9-final-design/rule.json",
    "design_receipt": ROOT / "results/phase3-9-final-design/receipt.json",
    "manifest": ROOT / "results/phase3-9-final-runs/manifest.json",
    "raw": ROOT / "results/phase3-9-final-runs/raw.jsonl.gz",
    "runs_receipt": ROOT / "results/phase3-9-final-runs/receipt.json",
    "cases": ROOT / "results/phase3-9-final-grade-v2/cases.jsonl",
    "grade_verification": ROOT / "results/phase3-9-final-grade-v2/verification.json",
    "prior_candidate": ROOT / "results/phase3-8-candidate/candidate.json",
}

ARMS = ("current", "candidate")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _clean(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _core(run):
    return _clean({k: run[k] for k in CORE_FIELDS})


def _read_json(path):
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Missing or unreadable frozen input: {path}") from exc
    return json.loads(raw.decode("utf-8")), sha256(raw).hexdigest(), raw


def _display_path(path):
    try:
        return Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return str(Path(path))


def _validate_seeds(seeds):
    if isinstance(seeds, (str, bytes)):
        raise ValueError("seeds must be a non-empty sequence of integer seeds")
    try:
        values = tuple(seeds)
    except TypeError as exc:
        raise ValueError("seeds must be a non-empty sequence of integer seeds") from exc
    _require(values and all(isinstance(s, int) and not isinstance(s, bool) for s in values),
             "seeds must contain integers")
    _require(len(set(values)) == len(values), f"Duplicate seeds requested: {values}")
    return values


def _thresholds(config):
    limits = Limits()
    return {
        "current": {
            "drift_warning_m": limits.drift_warning_m,
            "aperture_change_m": limits.aperture_change_m,
            "drift_with_aperture_m": limits.drift_with_aperture_m,
            "drift_alone_m": limits.drift_alone_m,
        },
        "candidate": {
            "xy_m": .012,
            "z_m": .004,
            "opening_m": config["aperture_m"] if config["kind"] == "axes" else None,
            "total_m": .012 if config["kind"] == "wide" else None,
        },
    }


def _load_frozen(wanted_seeds):
    src = dict(SOURCES)

    design, design_sha, _ = _read_json(src["design"])
    candidate_card, candidate_sha, candidate_bytes = _read_json(src["candidate"])
    _, rule_sha, _ = _read_json(src["rule"])
    design_receipt, _, _ = _read_json(src["design_receipt"])
    manifest, manifest_sha, _ = _read_json(src["manifest"])
    runs_receipt, _, _ = _read_json(src["runs_receipt"])
    grade_ver, _, _ = _read_json(src["grade_verification"])
    prior_candidate = Path(src["prior_candidate"])
    try:
        prior_bytes = prior_candidate.read_bytes()
    except OSError as exc:
        raise ValueError(f"Missing prior candidate card: {prior_candidate}") from exc

    raw_path = Path(src["raw"])
    cases_path = Path(src["cases"])
    try:
        raw_sha = digest(raw_path)
        cases_sha = digest(cases_path)
    except OSError as exc:
        raise ValueError(f"Missing archive or grade cases file: {exc}") from exc

    _require(design_sha == design_receipt.get("design_sha256") == manifest.get("design_sha256")
             == grade_ver.get("design_sha256"), "Design hash chain mismatch")
    _require(design_receipt.get("instances") == len(design.get("layouts", [])),
             "Design receipt instance count mismatch")
    _require(rule_sha == design["contract"].get("rule_sha256") == manifest.get("rule_sha256")
             == grade_ver.get("rule_sha256"), "Rule hash chain mismatch")
    _require(candidate_sha == sha256(prior_bytes).hexdigest() and candidate_bytes == prior_bytes,
             "Final candidate differs from phase3-8-candidate candidate.json")
    _require(candidate_sha == design["contract"].get("candidate_sha256")
             == manifest.get("candidate_sha256") == grade_ver.get("candidate_sha256"),
             "Candidate hash binding mismatch")

    config = candidate_card["selected"]["config"]
    _require(candidate_card.get("status") == "selected" and manifest.get("config") == config,
             "Candidate config differs from run manifest")
    _require(candidate_card["selected"].get("name") == monitor_name(config),
             "Candidate name does not match config")

    layouts = design["layouts"]
    instances = runs_receipt.get("instances")
    _require(manifest.get("layouts") == layouts and isinstance(instances, int)
             and len(layouts) == instances and runs_receipt.get("runs") == 2 * instances,
             "Manifest layouts differ from frozen design")
    _require(runs_receipt.get("manifest_sha256") == manifest_sha
             and runs_receipt.get("raw_sha256") == raw_sha, "Run manifest/raw hash mismatch")
    _require(grade_ver.get("source", {}).get("manifest_sha256") == manifest_sha
             and grade_ver.get("source", {}).get("raw_sha256") == raw_sha
             and grade_ver.get("cases_sha256") == cases_sha
             and grade_ver.get("evidence_complete") is True, "Grade evidence chain mismatch")

    for rel, expected in design["contract"]["runtime"]["sha256"].items():
        target = next((p for p in (ROOT / rel, ROOT / "harness" / rel) if p.is_file()), None)
        _require(target is not None and digest(target) == expected,
                 f"Frozen runtime source changed: {rel}")
    _require(digest(ROOT / "evolution_monitor.py") == manifest.get("collector_sha256"),
             "evolution_monitor.py differs from collector")
    _require(digest(ROOT / "generation_cells.py") == grade_ver.get("grader_sha256"),
             "Formal grader source differs from grade verification")

    layout_by_seed = {}
    for item in layouts:
        seed = item.get("seed")
        _require(seed not in layout_by_seed, f"Duplicate layout seed {seed}")
        layout_by_seed[seed] = item
    missing = [s for s in wanted_seeds if s not in layout_by_seed]
    _require(not missing, f"Seeds not present in frozen final design: {missing}")

    archive_rows = {}
    raw_count = 0
    try:
        with gzip.open(raw_path, "rt", encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                _require(bool(line.strip()), f"Blank line in raw archive at {number}")
                row = json.loads(line)
                _require(raw_count < len(layouts) and row.get("layout") == layouts[raw_count],
                         f"Archive layout order mismatch at line {number}")
                _require(isinstance(row.get("runs"), dict)
                         and set(row["runs"]) == set(ARMS), f"Incomplete pair at line {number}")
                seed = row["layout"]["seed"]
                if seed in wanted_seeds:
                    _require(seed not in archive_rows, f"Duplicate archive seed {seed}")
                    archive_rows[seed] = (number, row)
                raw_count += 1
    except OSError as exc:
        raise ValueError(f"Cannot read raw archive: {exc}") from exc
    _require(raw_count == instances and set(archive_rows) == set(wanted_seeds),
             "Archive row count or selected seeds missing")

    try:
        case_lines = cases_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"Cannot read grade cases: {exc}") from exc
    _require(len(case_lines) == instances, "Grade cases line count differs from manifest")
    grade_by_seed = {}
    grades = []
    for number, line in enumerate(case_lines, 1):
        grade_case = json.loads(line)
        _require(grade_case.get("raw_line") == number
                 and grade_case.get("layout") == layouts[number - 1],
                 f"Grade case binding mismatch at line {number}")
        seed = grade_case["layout"]["seed"]
        _require(seed not in grade_by_seed, f"Duplicate grade case seed {seed}")
        grade_by_seed[seed] = (number, grade_case)
        grades.append(grade_case)
    _require(all(s in grade_by_seed for s in wanted_seeds), "Selected seed missing formal grade case")
    total = grade_ver.get("total", {})
    _require(total.get("instances") == len(grades)
             and total.get("current") == sum(c["current"]["success"] for c in grades)
             and total.get("candidate") == sum(c["candidate"]["success"] for c in grades)
             and total.get("gained") == sum(c["gained"] for c in grades)
             and total.get("lost") == sum(c["lost"] for c in grades),
             "Grade verification totals do not match cases.jsonl")

    input_sha = {
        "design.json": design_sha, "candidate.json": candidate_sha, "rule.json": rule_sha,
        "design_receipt.json": digest(src["design_receipt"]), "manifest.json": manifest_sha,
        "raw.jsonl.gz": raw_sha, "runs_receipt.json": digest(src["runs_receipt"]),
        "cases.jsonl": cases_sha, "grade_verification.json": digest(src["grade_verification"]),
        "prior_candidate.json": sha256(prior_bytes).hexdigest(),
    }
    source_files = {key: _display_path(path) for key, path in src.items()}
    source_files["raw.jsonl.gz"] = _display_path(raw_path)
    source_files["cases.jsonl"] = _display_path(cases_path)
    return dict(layout_by_seed=layout_by_seed, archive_rows=archive_rows,
                grade_by_seed=grade_by_seed, config=config, card=candidate_card,
                input_sha=input_sha, source_files=source_files)


def _verify_run(layout, run, config):
    _require(isinstance(run, dict) and all(k in run for k in
             ("result", "trace", "actions", "checks", "decisions", "planning", "wall_seconds")),
             "Run record is missing required fields")
    result = run["result"]
    n = result.get("steps")
    _require(isinstance(n, int) and n >= 1, "Invalid result steps")
    _require(len(run["trace"]) == len(run["checks"]) == len(run["actions"]) + 1 == n + 1,
             "Trace, checks and actions lengths do not align")
    _require(result.get("seed") == layout["seed"] and result.get("task") == layout["task"]
             and result.get("max_steps") == 80, "Run seed/task/budget differs from layout")
    for i, (row, check) in enumerate(zip(run["trace"], run["checks"], strict=True)):
        _require(row.get("step") == i and check.get("env_step") == i
                 and row.get("block") == row["observation"][3:6]
                 and row.get("grip") == row["observation"][:3]
                 and row.get("goal") == layout["goal_xyz"]
                 and isclose(row["error_m"], dist(row["block"], row["goal"]), abs_tol=1e-10),
                 f"Inconsistent observation row at step {i}")
        if i < n:
            _require(check.get("executed_step") == i + 1
                     and run["actions"][i]["step"] == i + 1
                     and run["actions"][i]["applied_action"] == run["trace"][i + 1]["action"],
                     f"Action/check misalignment at step {i + 1}")
    physical(layout, run, config)
    metrics = run_metrics(layout, run, config)
    return metrics


def _compare_grade_metrics(metrics, graded):
    _require(set(metrics) == set(graded), "run_metrics keys differ from formal grade case")
    for key in metrics:
        if key == "wall_seconds":
            continue
        _require(metrics[key] == graded[key], f"Metric {key} differs from formal grade case")


def _stop_boundary(run):
    if run["result"]["end_reason"] != "gate_blocked":
        return None
    n = run["result"]["steps"]
    last_decision = run["decisions"][-1]
    gate = run["checks"][-1].get("gate") or {}
    _require(gate.get("allow") is False and run["checks"][-1]["executed_step"] is None
             and last_decision.get("reason") == "gate_blocked"
             and last_decision.get("env_step") == n
             and last_decision.get("rejected_step") == n + 1, "Malformed gate-blocked boundary")
    return dict(observation_step=n, rejected_step=last_decision["rejected_step"],
                blocked_stage=last_decision.get("blocked_stage"),
                gate_reason=last_decision.get("gate_reason"),
                monitor_reason=run["checks"][-1]["monitor"]["reason"])


def _render_run(run, frames, seen):
    result, trace, actions = run["result"], run["trace"], run["actions"]
    ids = []
    key = sha256(json.dumps([
        result["seed"], result["task"], result["goal"],
        result["route"]["checkpoints"], result["route"]["radius_m"],
    ], sort_keys=True).encode("utf-8"))
    with RouteScene(result, trace) as scene:
        for row, sub in scene.play():
            if sub not in (0, SAMPLES):
                continue
            step = row["step"]
            _require(step == len(ids), "Replay observation step out of order")
            _require(arm.contacts(scene.raw) == {k: row[k] for k in ("fingers", "table")},
                     "Replayed contact mismatch")
            _require(row["block"] == row["observation"][3:6]
                     and row["grip"] == row["observation"][:3], "Replayed block/grip mismatch")
            if step:
                _require(actions[step - 1]["applied_action"] == row["action"],
                         "Replayed applied action mismatch")
            key.update(json.dumps(row["action"], separators=(",", ":")).encode("utf-8"))
            token = key.digest()
            if token not in seen:
                seen[token] = len(frames)
                frames.append(scene.frame())
            ids.append(seen[token])
    _require(len(ids) == len(trace), "Expected exactly one rendered frame per observation")
    return ids


def _arm_payload(side, run, config, candidate_config, frame_ids, thresholds):
    rows = []
    for i, row in enumerate(run["trace"]):
        monitor = run["checks"][i]["monitor"]
        delta = None
        warning = None
        if monitor.get("anchor_step") is not None and monitor.get("aperture_change_m") is not None:
            delta = components(public(run["trace"][monitor["anchor_step"]]), public(row))
            _require(abs(delta["total"] - monitor["drift_m"]) <= 1e-9
                     and abs(delta["opening"] - monitor["aperture_change_m"]) <= 1e-12,
                     "Components differ from monitor drift/aperture measurements")
            warning = monitor_warning(candidate_config, delta)
        gate = run["checks"][i].get("gate") or {}
        rows.append(dict(
            step=i, frame=frame_ids[i], stage=row["stage"], block=row["block"],
            fingers=row["fingers"], table=row["table"], error_m=row["error_m"],
            deltas=delta, candidate_warning=warning, verdict=monitor["verdict"],
            reason=monitor["reason"], gate_allow=gate.get("allow"), gate_reason=gate.get("reason"),
        ))
    label = "原版监测（现行默认）" if side == "current" else f"候选 {monitor_name(config)}"
    return dict(
        side=side, label=label, config=config, result=run["result"], trace=run["trace"],
        actions=run["actions"], checks=run["checks"], decisions=run["decisions"],
        planning=run["planning"], wall_seconds=run["wall_seconds"],
        end_step=run["result"]["steps"], executed_actions=len(run["actions"]),
        stop=_stop_boundary(run), thresholds=thresholds[side], rows=rows,
    )


def lane_frame_state(arm, step):
    """Return (observation_step, frame_id, frozen) shown at global slider position step."""
    index = max(0, min(int(step), arm["end_step"]))
    return index, arm["rows"][index]["frame"], int(step) > arm["end_step"]


def _build_case(seed, layout, raw_line, grade_line, grade_case, runs, metrics_map,
                frame_ids, candidate_config, thresholds, mode):
    current, candidate = runs["current"], runs["candidate"]
    _require(current["trace"][:61] == candidate["trace"][:61]
             and current["actions"][:60] == candidate["actions"][:60],
             "Candidate changed the pre-lowering physical prefix")
    shared_trace = 0
    while (shared_trace < min(len(current["trace"]), len(candidate["trace"]))
           and current["trace"][shared_trace] == candidate["trace"][shared_trace]):
        shared_trace += 1
    shared_actions = 0
    while (shared_actions < min(len(current["actions"]), len(candidate["actions"]))
           and current["actions"][shared_actions] == candidate["actions"][shared_actions]):
        shared_actions += 1

    cur_stop, cand_stop = _stop_boundary(current), _stop_boundary(candidate)
    fork = None
    rejected_step = None
    rejected_stage = None
    diverges = (shared_trace < max(len(current["trace"]), len(candidate["trace"]))
                or current["result"]["steps"] != candidate["result"]["steps"])
    if cur_stop and candidate["result"]["steps"] > cur_stop["observation_step"]:
        fork = cur_stop["observation_step"]
        rejected_step = cur_stop["rejected_step"]
        rejected_stage = cur_stop["blocked_stage"]
    elif cand_stop and current["result"]["steps"] > cand_stop["observation_step"]:
        fork = cand_stop["observation_step"]
        rejected_step = cand_stop["rejected_step"]
        rejected_stage = cand_stop["blocked_stage"]
    if fork is not None:
        _require(shared_trace == fork + 1 and shared_actions == fork,
                 "Fork observation step does not match shared physical prefix")

    cur_ids = frame_ids["current"]
    cand_ids = frame_ids["candidate"]
    _require(cur_ids[:shared_trace] == cand_ids[:shared_trace],
             "Shared physical prefix rendered to different frames")

    fork_detail = None
    if fork is not None:
        cm, km = current["checks"][fork], candidate["checks"][fork]
        cur_allow, cand_allow = (cm["gate"] or {}).get("allow"), (km["gate"] or {}).get("allow")
        fork_detail = dict(
            observation_step=fork, action_step=rejected_step, stage=rejected_stage,
            current_verdict=cm["monitor"]["verdict"], current_reason=cm["monitor"]["reason"],
            candidate_verdict=km["monitor"]["verdict"], candidate_reason=km["monitor"]["reason"],
            current_gate_allow=cur_allow, candidate_gate_allow=cand_allow,
            summary=(f"第 {fork} 步观测后决定分叉：原版监测 {cm['monitor']['reason']}"
                     f"（{cm['monitor']['verdict']}），门禁拒绝第 {rejected_step} 步 {rejected_stage}；"
                     f"候选判 {km['monitor']['reason']}（{km['monitor']['verdict']}），"
                     f"门禁{'放行' if cand_allow else '拒绝'}第 {rejected_step} 步。"),
        )

    gained, lost = grade_case["gained"], grade_case["lost"]
    if gained:
        role, title = "main", "下放误拦挽回例"
    elif not lost and current["result"]["success"] and candidate["result"]["success"]:
        role, title = "control", "正常对照（两臂均完成）"
    else:
        role, title = "other", "独立验收对照例"
    if seed == PAIR_SEEDS[0]:
        role, title = "main", "下放误拦挽回例"
    elif seed == PAIR_SEEDS[1]:
        role, title = "control", "正常对照（两臂均完成）"

    shared_label = (f"共享物理前缀：第 0–{shared_trace - 1} 步观测（共 {shared_trace} 个观测）与"
                    f"第 1–{shared_actions} 步实发动作（共 {shared_actions} 条）完全一致"
                    if shared_trace else "无共享物理前缀")

    current_arm = _arm_payload("current", current, None, candidate_config,
                               cur_ids, thresholds)
    candidate_arm = _arm_payload("candidate", candidate, candidate_config, candidate_config,
                                 cand_ids, thresholds)
    current_arm["metrics"] = metrics_map["current"]
    candidate_arm["metrics"] = metrics_map["candidate"]
    for arm_data in (current_arm, candidate_arm):
        arm_data["source_ref"] = dict(raw_line=raw_line, grade_line=grade_line)

    return dict(
        seed=seed, role=role, title=title, mode=mode, layout=layout, raw_line=raw_line,
        grade_line=grade_line, grade=dict(current=grade_case["current"],
                                         candidate=grade_case["candidate"], gained=gained, lost=lost,
                                         extra_steps=grade_case["extra_steps"]),
        diverges=diverges, fork_observation_step=fork, rejected_action_step=rejected_step,
        rejected_stage=rejected_stage, fork_detail=fork_detail,
        shared_observation_count=shared_trace, shared_action_count=shared_actions,
        last_shared_observation_step=shared_trace - 1 if shared_trace else None,
        shared_prefix_label=shared_label,
        horizon=max(current["result"]["steps"], candidate["result"]["steps"]),
        max_steps=current["result"]["max_steps"], dt=current["result"]["dt"],
        current=current_arm, candidate=candidate_arm,
    )


def build_payload(mode="archive", seeds=PAIR_SEEDS):
    if mode not in ("archive", "live"):
        raise ValueError(f"mode must be 'archive' or 'live', got {mode!r}")
    wanted = _validate_seeds(seeds)
    ctx = _load_frozen(wanted)
    candidate_config = _clean(ctx["config"])
    thresholds = _thresholds(candidate_config)

    frames, seen = [], {}
    cases = []
    live_archive_checks = []
    for seed in wanted:
        layout = ctx["layout_by_seed"][seed]
        raw_line, archive_row = ctx["archive_rows"][seed]
        grade_line, grade_case = ctx["grade_by_seed"][seed]
        _require(archive_row["layout"] == layout and grade_case["layout"] == layout,
                 "Layout differs between design, archive and grade case")

        runs, metrics_map, frame_ids = {}, {}, {}
        archive_runs = {side: _clean(archive_row["runs"][side]) for side in ARMS}
        for side, cfg in (("current", None), ("candidate", candidate_config)):
            if mode == "live":
                record = _clean(execute_layout(layout, cfg))
            else:
                record = archive_runs[side]
            metrics = _verify_run(layout, record, cfg)
            _compare_grade_metrics(metrics, grade_case[side])
            if mode == "live":
                same_core = _core(record) == _core(archive_runs[side])
                _require(same_core, f"Live {side} core trajectory differs from archive for {seed}")
            runs[side] = record
            metrics_map[side] = metrics
            frame_ids[side] = _render_run(record, frames, seen)
        if mode == "live":
            live_archive_checks.append(dict(seed=seed, current_core_equal=True,
                                            candidate_core_equal=True))

        case = _build_case(seed, layout, raw_line, grade_line, grade_case, runs, metrics_map,
                           frame_ids, candidate_config, thresholds, mode)
        cases.append(case)
        print(f"{mode} pair ready: seed {seed} ({case['title']}), unique frames {len(frames)}",
              flush=True)

    provenance = dict(
        mode=mode, source_label="存档回放" if mode == "archive" else "现场重跑",
        run_origin=("results/phase3-9-final-runs/raw.jsonl.gz 冻结成对存档" if mode == "archive"
                    else "evolution_monitor.execute_layout(layout, config) 现场真实重跑"),
        created=datetime.now().astimezone().isoformat(),
        seeds=list(wanted), candidate_name=monitor_name(candidate_config),
        candidate_config=candidate_config,
        current_label="原版监测（现行默认）", candidate_label=f"候选 {monitor_name(candidate_config)}",
        control_default="unchanged",
        control_note="控制默认不切换：原版监测仍是默认门禁，候选仅在独立对照中展示。",
        sample_note="每个案例为单个固定种子的单例回放，不增加样本量，不据此报告通过率或改善率。",
        step_convention=("进度与观测按观测步号 n 对齐（第 0 步为复位观测，第 n≥1 步观测由第 n 步动作产生）。"
                         "第 64 步观测后原版拒绝第 65 步动作，因此分歧在决定层，不在第 64 步动作之前。"),
        volatile_fields=["wall_seconds", "planning[].context.request_id", "planning[].elapsed_ms",
                         "planning[].proposal.request_id"],
        core_fields=list(CORE_FIELDS),
        input_sha256=ctx["input_sha"], source_files=ctx["source_files"],
        runtime_versions={k: version(k) for k in ("gymnasium", "gymnasium-robotics", "mujoco", "pillow")},
        renderer="review_routes.RouteScene + camera.Scene.play",
        replayed_observations=sum(len(a["trace"]) for c in cases for a in (c["current"], c["candidate"])),
        unique_frames=len(frames),
        verified=["input_hashes_and_bindings", "layout_and_candidate_binding",
                  "evolution_monitor.physical", "evolution_grade.run_metrics",
                  "formal_grade_metrics_except_wall_seconds", "observation_25d_and_goal_1e-8",
                  "contacts_and_applied_action", "shared_visual_prefix"],
        live_vs_archive=live_archive_checks,
    )
    payload = dict(schema=SCHEMA, provenance=provenance, thresholds=thresholds,
                   cases=cases, frames=frames)
    return _clean(payload)


def render_player(payload):
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    missing = {"schema", "provenance", "cases", "frames"} - set(payload)
    if missing:
        raise ValueError(f"payload is missing required keys: {sorted(missing)}")
    template = TEMPLATE.read_text(encoding="utf-8")
    script = SCRIPT.read_text(encoding="utf-8")
    if template.count("@PAIR_PAYLOAD@") != 1 or template.count("@PAIR_SCRIPT@") != 1:
        raise ValueError("Invalid pair_player template placeholders")
    if "</script>" in script.lower():
        raise ValueError("Script must not contain a closing script tag")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    data = data.replace("<", r"\u003c").replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
    html = template.replace("@PAIR_SCRIPT@", script).replace("@PAIR_PAYLOAD@", data)
    if "@PAIR_PAYLOAD@" in html or "@PAIR_SCRIPT@" in html:
        raise ValueError("Unreplaced template placeholder")
    return html


def generate(out, mode="archive", seeds=PAIR_SEEDS):
    out_path = Path(out)
    if os.path.lexists(out_path):
        raise FileExistsError(f"Refusing to overwrite existing path: {out_path}")
    payload = build_payload(mode=mode, seeds=seeds)
    html = render_player(payload)

    out_path.mkdir(parents=True, exist_ok=False)
    html_path = out_path / "replay.html"
    html_path.write_text(html, encoding="utf-8")

    runs_path = out_path / "runs.json"
    if mode == "live":
        runs_doc = dict(
            schema=LIVE_RUNS_SCHEMA, mode="live", created=payload["provenance"]["created"],
            design_sha256=payload["provenance"]["input_sha256"]["design.json"],
            candidate_sha256=payload["provenance"]["input_sha256"]["candidate.json"],
            candidate_config=payload["provenance"]["candidate_config"],
            volatile_fields=payload["provenance"]["volatile_fields"],
            core_fields=list(CORE_FIELDS), pairs=[],
        )
        for case in payload["cases"]:
            pair_runs = {}
            for side in ARMS:
                a = case[side]
                pair_runs[side] = {k: a[k] for k in
                                   (*CORE_FIELDS, "planning", "wall_seconds")}
            runs_doc["pairs"].append(dict(
                seed=case["seed"], layout=case["layout"], raw_line=case["raw_line"],
                runs=pair_runs, metrics={"current": case["current"]["metrics"],
                                         "candidate": case["candidate"]["metrics"]},
            ))
        runs_path.write_text(json.dumps(_clean(runs_doc), ensure_ascii=False, indent=2,
                                        allow_nan=False) + "\n", encoding="utf-8")

    report = dict(
        schema=VERIFICATION_SCHEMA, payload_schema=payload["schema"], mode=mode,
        source_label=payload["provenance"]["source_label"],
        out=str(out_path.resolve()), seeds=[c["seed"] for c in payload["cases"]],
        cases=len(payload["cases"]),
        case_summaries=[dict(
            seed=c["seed"], title=c["title"], role=c["role"], diverges=c["diverges"],
            shared_observation_count=c["shared_observation_count"],
            shared_action_count=c["shared_action_count"],
            fork_observation_step=c["fork_observation_step"],
            rejected_action_step=c["rejected_action_step"], horizon=c["horizon"],
            current=dict(success=c["current"]["result"]["success"], steps=c["current"]["end_step"],
                         end_reason=c["current"]["result"]["end_reason"],
                         final_error_m=c["current"]["result"]["final_error_m"]),
            candidate=dict(success=c["candidate"]["result"]["success"],
                           steps=c["candidate"]["end_step"],
                           end_reason=c["candidate"]["result"]["end_reason"],
                           final_error_m=c["candidate"]["result"]["final_error_m"]),
        ) for c in payload["cases"]],
        replayed_observations=payload["provenance"]["replayed_observations"],
        unique_frames=len(payload["frames"]), core_fields=list(CORE_FIELDS),
        volatile_fields=payload["provenance"]["volatile_fields"],
        live_vs_archive=payload["provenance"]["live_vs_archive"],
        verified=payload["provenance"]["verified"],
        input_sha256=payload["provenance"]["input_sha256"],
        control_default="unchanged",
        sample_note=payload["provenance"]["sample_note"],
        files=["replay.html", "verification.json"] + (["runs.json"] if mode == "live" else []),
        html_sha256=digest(html_path),
        runs_sha256=digest(runs_path) if runs_path.exists() else None,
        source_sha256={name: digest(HERE / name) for name in
                       ("pair.py", "pair_player.html.in", "pair_player.js")},
    )
    (out_path / "verification.json").write_text(
        json.dumps(_clean(report), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    return report


def _main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New output directory (must not exist)")
    parser.add_argument("--mode", choices=("archive", "live"), default="archive")
    parser.add_argument("--seeds", type=int, nargs="+", default=list(PAIR_SEEDS))
    args = parser.parse_args()
    report = generate(args.out, mode=args.mode, seeds=tuple(args.seeds))
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    _main()
