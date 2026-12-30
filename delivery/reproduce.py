"""Offline audit and full physical reproduction for the v1.0 delivery."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time
from time import perf_counter

REPO_ROOT = Path(__file__).resolve().parents[1]

VOLATILE_KEYS = frozenset({
    "wall_seconds", "current_wall_seconds", "candidate_wall_seconds", "created",
    "timestamp", "request_id", "elapsed_ms", "started_at", "finished_at", "wall_ms",
})

EXPECTED_39_FINAL = dict(instances=80, current=69, candidate=80, gained=11, lost=0, extra_steps=124)
EXPECTED_41_PATHS = {"targeted": ["25.0", "25.0+stop"], "random": ["25.0", "25.0+stop"]}
AUDIT_39_DIFFERENCE_WHITELIST = [
    "manifest.created (generation timestamp)",
    "run/verification wall_seconds and derived timing sums (measured simulator wall time)",
    "planning request_id and elapsed_ms (per-call identifiers and local latency)",
    "receipt manifest_sha256/raw_sha256 and derived cases_sha256/previous_grade_sha256 hashes "
    "when the underlying difference is solely a whitelisted field",
]

FEEDBACK_BATCHES = ("r1-targeted", "r1-random", "r2-targeted", "r2-random", "final")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def require_file(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Missing required frozen evidence: {path}")
    return path


def require_dir(path):
    path = Path(path)
    if not path.is_dir():
        raise FileNotFoundError(f"Missing required directory: {path}")
    return path


def ensure(condition, message):
    if not condition:
        raise ValueError(message)


def validate_new_output(out, root=None):
    root = Path(root or REPO_ROOT).resolve()
    out = Path(out)
    out = out.resolve() if out.is_absolute() else (Path.cwd() / out).resolve()
    if out.exists():
        raise FileExistsError(f"Output already exists; choose a new directory: {out}")
    if out == root or out in root.parents:
        raise ValueError(f"Output cannot be the project root or its ancestor: {out}")
    for protected in (root / "results", root / "harness", root / "delivery", root / ".venv"):
        if out == protected or protected in out.parents:
            raise ValueError(f"Output cannot be inside protected directory {protected}: {out}")
    return out


@contextmanager
def project_cwd(root):
    root = Path(root).resolve()
    previous_cwd = Path.cwd()
    previous_path = list(sys.path)
    os.chdir(root)
    if str(root) not in sys.path[:1]:
        sys.path.insert(0, str(root))
    try:
        yield root
    finally:
        os.chdir(previous_cwd)
        sys.path[:] = previous_path


def strip_volatile(value):
    if isinstance(value, dict):
        return {k: strip_volatile(v) for k, v in value.items() if k not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [strip_volatile(v) for v in value]
    return value


def diff_leaves(fresh, archive, path=""):
    diffs = []
    if isinstance(fresh, dict) and isinstance(archive, dict):
        for key in sorted(set(fresh) | set(archive)):
            child = f"{path}.{key}" if path else str(key)
            if key not in fresh or key not in archive:
                diffs.append((child, fresh.get(key), archive.get(key)))
            else:
                diffs.extend(diff_leaves(fresh[key], archive[key], child))
    elif isinstance(fresh, list) and isinstance(archive, list):
        if len(fresh) != len(archive):
            diffs.append((f"{path}.__len__", len(fresh), len(archive)))
        for index, (a, b) in enumerate(zip(fresh, archive)):
            diffs.extend(diff_leaves(a, b, f"{path}[{index}]"))
    elif fresh != archive:
        diffs.append((path, fresh, archive))
    return diffs


def _allowed_39_diff(path):
    leaf = path.rsplit(".", 1)[-1]
    if leaf in VOLATILE_KEYS:
        return True
    if leaf in ("manifest_sha256", "raw_sha256", "cases_sha256", "previous_grade_sha256"):
        return True
    if path.endswith(".evidence.final") or path.endswith("release_evidence_final"):
        return True
    return False


def partition_diffs(diffs, predicate):
    allowed, unexpected = [], []
    for item in diffs:
        (allowed if predicate(item[0]) else unexpected).append(item)
    return allowed, unexpected


def summarize_pair_rows(cases):
    total = dict(
        instances=len(cases),
        current=sum(bool(r["current"]["success"]) for r in cases),
        candidate=sum(bool(r["candidate"]["success"]) for r in cases),
        gained=sum(bool(r["gained"]) for r in cases),
        lost=sum(bool(r["lost"]) for r in cases),
        extra_steps=sum(r["extra_steps"] for r in cases),
    )
    return total


def check_39_totals(total, expected=EXPECTED_39_FINAL):
    mismatches = {k: {"actual": total.get(k), "expected": v}
                  for k, v in expected.items() if total.get(k) != v}
    if mismatches:
        raise ValueError(f"3.9 final totals mismatch: {mismatches}")
    return {k: total[k] for k in expected}


def case_outcome_tuple(row):
    return (
        row["layout"]["seed"] if "layout" in row else row.get("seed"),
        row["current"]["success"], row["candidate"]["success"],
        row["current"].get("end_reason"), row["candidate"].get("end_reason"),
        row["gained"], row["lost"], row["extra_steps"],
    )


def compare_case_outcomes(fresh_cases, archive_cases):
    ensure(len(fresh_cases) == len(archive_cases),
           f"Case count differs: {len(fresh_cases)} vs {len(archive_cases)}")
    differences = []
    for index, (fresh, archive) in enumerate(zip(fresh_cases, archive_cases)):
        a, b = case_outcome_tuple(fresh), case_outcome_tuple(archive)
        if a != b:
            differences.append(dict(index=index, fresh=list(a), archive=list(b)))
    return differences


def check_39_release_compatible(assessment):
    ensure(assessment.get("action") == "accept_candidate_opt_in"
           and assessment.get("accepted") is True
           and assessment.get("final_runs") == 80,
           f"Unexpected 3.9 release decision: {assessment.get('action')}, {assessment.get('accepted')}")
    if assessment.get("final") is not None:
        check_39_totals(assessment["final"])
    return dict(action=assessment["action"], accepted=True, final_runs=80,
                stable=assessment.get("stable"))


def verify_41_outcome(assessment, versions=None, expected_paths=None):
    expected_paths = expected_paths or EXPECTED_41_PATHS
    paths = versions["paths"] if versions is not None else expected_paths
    ensure(paths == expected_paths, f"4.1 version paths changed: {paths}")
    ensure(assessment.get("winners") == ["tie", "tie"],
           f"4.1 expected two ties, got {assessment.get('winners')}")
    ensure(assessment.get("defaults_changed") is False, "4.1 default controller must not change")
    progression = {}
    for arm in ("targeted", "random"):
        arm_data = assessment["arms"][arm]
        ensure(arm_data["versions"] == paths[arm] and arm_data["opt_in"] is True,
               f"4.1 {arm} version/opt-in mismatch")
        progression[arm] = {}
        for phase in ("0", "38"):
            r1, r2 = arm_data["measures"]["r1"][phase], arm_data["measures"]["r2"][phase]
            ensure((r1["before"], r1["controlled"], r1["lost"]) == (94, 109, 0),
                   f"4.1 {arm} R1 {phase} progression mismatch")
            ensure((r2["before"], r2["controlled"], r2["lost"]) == (109, 120, 0),
                   f"4.1 {arm} R2 {phase} progression mismatch")
            progression[arm][phase] = [r1["before"], r1["controlled"], r2["controlled"]]
    return dict(paths=paths, winners=list(assessment["winners"]),
                controlled_progression=progression, defaults_changed=False)


def feedback_costs(root):
    root = Path(root)
    batches, total_physical = {}, 0
    for name in FEEDBACK_BATCHES:
        folder = root / name
        verification = read_json(require_file(folder / "verification.json"))
        audit = read_json(require_file(folder / "audit.json"))
        n = 120 if name == "final" else 80
        ensure(sum(verification["waves"]) == verification["physical"] == audit["episodes"],
               f"4.1 wave/episode accounting mismatch in {name}")
        ensure(verification["physical"] <= 4 * n and audit["exact"] is True
               and audit["prefix_checks"] == n - 40,
               f"4.1 physical budget or audit failure in {name}")
        batches[name] = dict(waves=verification["waves"], physical=verification["physical"],
                             executions_budget=4 * n, prefix_checks=audit["prefix_checks"])
        total_physical += verification["physical"]
    return dict(batches=batches, total_physical=total_physical, budget_multiple="<=4N per batch")


def _match_byte_files(pairs):
    report = {}
    for label, (fresh, archive) in pairs.items():
        fresh, archive = require_file(fresh), require_file(archive)
        fb, ab = fresh.read_bytes(), archive.read_bytes()
        record = dict(fresh_sha256=sha256_bytes(fb), archive_sha256=sha256_bytes(ab),
                      bytes=len(fb), byte_equal=fb == ab)
        ensure(fb == ab, f"Byte comparison failed for {label} ({fresh} vs {archive})")
        report[label] = record
    return report


def _paired_archive_check(folder):
    folder = Path(folder)
    rows = read_jsonl(require_file(folder / "cases.jsonl"))
    verification = read_json(require_file(folder / "verification.json"))
    ensure(len(rows) == 80 and sha256_file(folder / "cases.jsonl") == verification["cases_sha256"],
           f"Case archive hash/count mismatch in {folder}")
    total = summarize_pair_rows(rows)
    for key, value in total.items():
        ensure(verification["total"][key] == value, f"Archive total mismatch {folder}: {key}")
    return verification, rows


def environment_info(root):
    from harness.experience import fingerprint
    versions = {}
    for name in ("gymnasium", "gymnasium-robotics", "mujoco", "numpy"):
        try:
            from importlib.metadata import version
            versions[name] = version(name)
        except Exception as exc:
            versions[name] = f"unavailable: {exc}"
    return dict(python=sys.version.split()[0], python_executable=sys.executable,
                platform=platform.platform(), machine=platform.machine(),
                root=str(root), package_versions=versions, fingerprint=fingerprint(),
                cpu_count=os.cpu_count())


def run_audit(root, out_dir, progress=print):
    root = Path(root).resolve()
    out_dir = validate_new_output(out_dir, root)
    started = perf_counter()
    out_dir.mkdir(parents=True)
    work = out_dir / "recomputed"
    work.mkdir()
    results = root / "results"
    hashes, stages = {}, {}
    t_audit = perf_counter()
    with project_cwd(root):
        import capability_grade
        import evolution_grade
        import evolution_release
        import evolution_safety
        import capability_profile
        import evolution_select
        import generation_cells
        import generation_compare
        import generation_grade
        import generation_release
        import task_generation
        import feedback_run
        import recount_41

        t0 = perf_counter()
        stage_37_dir = work / "phase3-7-grade"
        capability_grade.grade(results / "phase3-7-design", results / "phase3-7-runs", stage_37_dir)
        matched = _match_byte_files({
            "phase3-7-grade/verification.json": (stage_37_dir / "verification.json", results / "phase3-7-grade/verification.json"),
            "phase3-7-grade/cases.jsonl": (stage_37_dir / "cases.jsonl", results / "phase3-7-grade/cases.jsonl"),
        })
        grade37 = read_json(stage_37_dir / "verification.json")
        ensure(grade37["total"]["successes"] == 76 and grade37["total"]["runs"] == 80
               and len(grade37["matrix"]) == 10 and all(len(m["outcomes"]) == 8 for m in grade37["matrix"])
               and sum(m["score"] for m in grade37["matrix"]) == 76,
               "3.7 10x8 matrix does not sum to 76/80")
        follow37 = read_json(require_file(results / "phase3-7-followup/verification.json"))
        ensure(follow37["grade_sha256"] == sha256_file(results / "phase3-7-grade/verification.json")
               and follow37["diagnostic_sha256"] == sha256_file(results / "phase3-7-followup/diagnostic.jsonl.gz")
               and follow37["blocked"] == 4, "3.7 follow-up hash binding failed")
        replay37 = read_json(require_file(results / "phase3-7-replay/verification.json"))
        ensure(replay37["exact"] and replay37["episodes"] == 80, "3.7 replay archive not exact")
        hashes.update(matched)
        stages["phase3_7"] = dict(passed=True, matrix_total=76, total=80, all_pass_tasks=grade37["total"]["all_pass_tasks"],
                                 failures=80 - 76, physical_rerun=False, elapsed_seconds=time.perf_counter() - t0)

        t0 = perf_counter()
        capability_profile.emit(work / "phase3-8-profile")
        evolution_select.select(work / "phase3-8-candidate")
        cand38 = work / "phase3-8-candidate/candidate.json"
        evolution_safety.evaluate(cand38, work / "phase3-8-safety-validation")
        evolution_grade.grade(results / "phase3-7-design", results / "phase3-8-train-runs", cand38, work / "phase3-8-train-grade")
        evolution_grade.grade(results / "phase3-8-validation-design", results / "phase3-8-validation-runs", cand38, work / "phase3-8-validation-grade")
        evolution_release.release(cand38, work / "phase3-8-train-grade", work / "phase3-8-safety-validation",
                                  work / "phase3-8-validation-grade", None, work / "phase3-8-release")
        pairs = {
            "phase3-8-profile/profile.json": "phase3-8-profile/profile.json",
            "phase3-8-profile/decision.json": "phase3-8-profile/decision.json",
            "phase3-8-candidate/candidate.json": "phase3-8-candidate/candidate.json",
            "phase3-8-candidate/evaluation.json": "phase3-8-candidate/evaluation.json",
            "phase3-8-safety-validation/verification.json": "phase3-8-safety-validation/verification.json",
            "phase3-8-train-grade/verification.json": "phase3-8-train-grade/verification.json",
            "phase3-8-train-grade/cases.jsonl": "phase3-8-train-grade/cases.jsonl",
            "phase3-8-validation-grade/verification.json": "phase3-8-validation-grade/verification.json",
            "phase3-8-validation-grade/cases.jsonl": "phase3-8-validation-grade/cases.jsonl",
            "phase3-8-release/assessment.json": "phase3-8-release/assessment.json",
        }
        matched = _match_byte_files({k: (work / v, results / k) for k, v in pairs.items()})
        train38 = read_json(work / "phase3-8-train-grade/verification.json")
        val38 = read_json(work / "phase3-8-validation-grade/verification.json")
        rel38 = read_json(work / "phase3-8-release/assessment.json")
        safety38 = read_json(work / "phase3-8-safety-validation/verification.json")
        ensure(train38["total"]["current"] == 76 and train38["total"]["candidate"] == 80
               and train38["total"]["gained"] == 4 and train38["total"]["lost"] == 0,
               "3.8 train paired totals mismatch")
        ensure(val38["total"]["current"] == 80 and val38["total"]["candidate"] == 80
               and val38["total"]["gained"] == 0 and val38["passed"] is False,
               "3.8 validation should have no gain and fail the gain gate")
        decision38 = rel38["decision"]
        ensure(decision38["action"] == "keep_original" and decision38["accepted"] is False
               and decision38["final_runs"] == 0 and "final_not_authorized" in decision38["reasons"]
               and not (results / "phase3-8-test-runs").exists(),
               "3.8 release should keep original with zero final runs")
        ensure(safety38["passed"] and safety38["metrics"]["current_late_missed"] == 259
               and safety38["metrics"]["candidate_late_missed"] == 58,
               "3.8 safety validation metrics mismatch")
        for split in ("train", "validation"):
            rep = read_json(require_file(results / f"phase3-8-{split}-replay/verification.json"))
            ensure(rep["exact"] and rep["episodes"] == 160
                   and rep["raw_sha256"] == sha256_file(results / f"phase3-8-{split}-runs/raw.jsonl.gz"),
                   f"3.8 {split} replay evidence mismatch")
        hashes.update(matched)
        stages["phase3_8"] = dict(
            passed=True, selected_candidate="axes_2mm",
            train=dict(current=76, candidate=80), validation=dict(current=80, candidate=80, gained=0),
            safety=dict(current_late_missed=259, candidate_late_missed=58),
            decision=decision38["action"], final_runs=0, physical_rerun=False,
            elapsed_seconds=time.perf_counter() - t0)

        t0 = perf_counter()
        task_generation.emit(work / "phase3-9-rule")
        generation_grade.grade(results / "phase3-9-targeted-design", results / "phase3-9-targeted-runs",
                               results / "phase3-9-targeted-design/candidate.json", work / "targeted-grade-v1")
        generation_cells.revise(work / "targeted-grade-v1", work / "phase3-9-targeted-grade-v2")
        generation_compare.compare(work / "phase3-8-validation-grade", work / "phase3-9-targeted-grade-v2",
                                   work / "phase3-9-comparison-v2")
        generation_release.release(work / "phase3-9-comparison-v2/comparison.json",
                                   results / "phase3-9-final-grade-v2", work / "phase3-9-release-v2")
        matched = _match_byte_files({
            "phase3-9-rule/rule.json": (work / "phase3-9-rule/rule.json", results / "phase3-9-rule/rule.json"),
            "phase3-9-targeted-grade-v2/verification.json": (work / "phase3-9-targeted-grade-v2/verification.json", results / "phase3-9-targeted-grade-v2/verification.json"),
            "phase3-9-targeted-grade-v2/cases.jsonl": (work / "phase3-9-targeted-grade-v2/cases.jsonl", results / "phase3-9-targeted-grade-v2/cases.jsonl"),
            "phase3-9-comparison-v2/comparison.json": (work / "phase3-9-comparison-v2/comparison.json", results / "phase3-9-comparison-v2/comparison.json"),
            "phase3-9-release-v2/assessment.json": (work / "phase3-9-release-v2/assessment.json", results / "phase3-9-release-v2/assessment.json"),
        })
        final_verification, final_rows = _paired_archive_check(results / "phase3-9-final-grade-v2")
        check_39_totals(final_verification["total"])
        design39 = results / "phase3-9-final-design"
        ensure(final_verification["design_sha256"] == sha256_file(design39 / "design.json")
               and final_verification["rule_sha256"] == sha256_file(design39 / "rule.json")
               and final_verification["candidate_sha256"] == sha256_file(design39 / "candidate.json"),
               "3.9 final grade hash binding mismatch")
        replay39 = read_json(require_file(results / "phase3-9-final-replay/verification.json"))
        ensure(replay39["exact"] and replay39["episodes"] == 160, "3.9 archived final replay not exact")
        release39 = read_json(work / "phase3-9-release-v2/assessment.json")
        check_39_release_compatible(release39)
        comparison39 = read_json(work / "phase3-9-comparison-v2/comparison.json")
        ensure(comparison39["passed"] and comparison39["discriminative"]
               and comparison39["comparison"]["ordinary"]["baseline_failures"] == 0
               and comparison39["comparison"]["targeted"]["baseline_failures"] == 11,
               "3.9 comparison discrimination mismatch")
        hashes.update(matched)
        stages["phase3_9"] = dict(
            passed=True, rule=read_json(work / "phase3-9-rule/rule.json")["selected"],
            comparison=dict(ordinary_baseline_failures=0, targeted_baseline_failures=11,
                            targeted_mixed_cells=comparison39["comparison"]["targeted"]["mixed_cells"]),
            final=check_39_totals(final_verification["total"]), release=check_39_release_compatible(release39),
            targeted_grade_byte_equal=True, physical_rerun=False, elapsed_seconds=time.perf_counter() - t0)

        t0 = perf_counter()
        archive41 = results / "phase4-1"
        watch = [archive41 / name for name in ("manifest.json", "versions.json", "assessment.json")]
        watch += [archive41 / name / "verification.json" for name in FEEDBACK_BATCHES]
        before = {str(p.relative_to(root)): (sha256_file(p), p.stat().st_mtime_ns) for p in watch}
        feedback_run.experiment(archive41, run=False, physical=False)
        after = {str(p.relative_to(root)): (sha256_file(p), p.stat().st_mtime_ns) for p in watch}
        ensure(before == after, "Audit modified frozen phase4-1 archive files")
        assessment41 = read_json(archive41 / "assessment.json")
        versions41 = read_json(archive41 / "versions.json")
        verified41 = verify_41_outcome(assessment41, versions41)
        recount = recount_41.recount(archive41)
        saved_recount = read_json(require_file(archive41 / "recount.json"))
        ensure(recount == saved_recount, "Official 4.1 recount differs from saved recount.json")
        costs = feedback_costs(archive41)
        ensure(recount["physical"] == costs["total_physical"] == 1560 and recount["prefixes"] == 240,
               "4.1 physical/prefix totals differ from 1560/240")
        stages["phase4_1"] = dict(
            passed=True, mode="experiment(existing_root, run=False, physical=False) + recount_41.recount",
            outcome=verified41, costs=costs, assessment_sha256=sha256_file(archive41 / "assessment.json"),
            archive_files_unchanged=True, physical_rerun=False, elapsed_seconds=time.perf_counter() - t0)

    summary = dict(
        schema="robot-arm-harness-audit-v1",
        mode="offline_recompute_no_new_physics",
        passed=True,
        api_cost=dict(api_calls=0, cost=0.0, currency="CNY"),
        elapsed_seconds=time.perf_counter() - started,
        environment=environment_info(root),
        results=stages,
        verified_file_hashes=hashes,
    )
    write_json(out_dir / "summary.json", summary)
    progress(f"audit passed in {summary['elapsed_seconds']:.1f}s -> {out_dir / 'summary.json'}")
    return summary


def _run_39_fresh(root, out_dir, progress):
    results = root / "results"
    protocol = results / "phase3-9-final-design"
    candidate = protocol / "candidate.json"
    stage_dir = out_dir / "phase3_9_final"
    runs_dir, grade_v1, grade_v2 = stage_dir / "runs", stage_dir / "grade_v1", stage_dir / "grade_v2"
    replay_dir, release_dir = stage_dir / "replay", stage_dir / "release"

    import evolution_replay
    import generation_cells
    import generation_grade
    import generation_release
    import generation_suite

    t0 = perf_counter()
    generation_suite.collect(protocol, candidate, runs_dir)
    collect_seconds = perf_counter() - t0
    t1 = perf_counter()
    generation_grade.grade(protocol, runs_dir, candidate, grade_v1)
    generation_cells.revise(grade_v1, grade_v2)
    evolution_replay.replay_batch(runs_dir, replay_dir)
    generation_release.release(results / "phase3-9-comparison-v2/comparison.json", grade_v2, release_dir)
    grading_seconds = perf_counter() - t1

    fresh_v = read_json(require_file(grade_v2 / "verification.json"))
    fresh_cases = read_jsonl(require_file(grade_v2 / "cases.jsonl"))
    archive_v, archive_cases = _paired_archive_check(results / "phase3-9-final-grade-v2")
    totals = check_39_totals(fresh_v["total"])
    outcome_diffs = compare_case_outcomes(fresh_cases, archive_cases)
    ensure(not outcome_diffs, f"3.9 per-case outcomes differ from archive: {outcome_diffs[:3]}")
    ensure(summarize_pair_rows(fresh_cases) == {k: totals[k] for k in
           ("instances", "current", "candidate", "gained", "lost", "extra_steps")},
           "3.9 summary totals disagree with case rows")

    normalized_fresh_v = dict(strip_volatile(fresh_v), source={k: v for k, v in fresh_v["source"].items()
                           if k not in ("manifest_sha256", "raw_sha256")},
                           cases_sha256=None, previous_grade_sha256=None)
    normalized_archive_v = dict(strip_volatile(archive_v), source={k: v for k, v in archive_v["source"].items()
                             if k not in ("manifest_sha256", "raw_sha256")},
                             cases_sha256=None, previous_grade_sha256=None)
    allowed_v, unexpected_v = partition_diffs(diff_leaves(normalized_fresh_v, normalized_archive_v),
                                              _allowed_39_diff)
    ensure(not unexpected_v, f"3.9 verification differs outside whitelist: {unexpected_v[:3]}")

    case_metric_diffs = []
    for i, (fc, ac) in enumerate(zip(fresh_cases, archive_cases)):
        for path, a, b in diff_leaves(strip_volatile(fc), strip_volatile(ac), f"cases[{i}]"):
            case_metric_diffs.append((path, a, b))

    fresh_replay = read_json(require_file(replay_dir / "verification.json"))
    archive_replay = read_json(require_file(results / "phase3-9-final-replay/verification.json"))
    ensure(fresh_replay["exact"] is True and fresh_replay["episodes"] == 160
           and fresh_replay["observations"] == archive_replay["observations"],
           "3.9 fresh physical replay verification failed")

    fresh_release = read_json(release_dir / "assessment.json")
    check_39_release_compatible(fresh_release)
    ensure(fresh_release["comparison"] == read_json(results / "phase3-9-release-v2/assessment.json")["comparison"],
           "3.9 fresh release comparison summary differs from archive")

    manifest_fresh = read_json(runs_dir / "manifest.json")
    manifest_archive = read_json(require_file(results / "phase3-9-final-runs/manifest.json"))
    manifest_diffs = diff_leaves(manifest_fresh, manifest_archive)
    _, manifest_unexpected = partition_diffs(manifest_diffs, _allowed_39_diff)
    ensure(not manifest_unexpected, f"3.9 manifest differs outside whitelist: {manifest_unexpected[:3]}")

    hashes = {}
    for label, path in (
        ("archive_design", protocol / "design.json"),
        ("archive_final_verification", results / "phase3-9-final-grade-v2/verification.json"),
        ("archive_final_cases", results / "phase3-9-final-grade-v2/cases.jsonl"),
        ("archive_comparison", results / "phase3-9-comparison-v2/comparison.json"),
        ("archive_release", results / "phase3-9-release-v2/assessment.json"),
        ("fresh_manifest", runs_dir / "manifest.json"),
        ("fresh_raw_jsonl_gz", runs_dir / "raw.jsonl.gz"),
        ("fresh_receipt", runs_dir / "receipt.json"),
        ("fresh_grade_v2_verification", grade_v2 / "verification.json"),
        ("fresh_grade_v2_cases", grade_v2 / "cases.jsonl"),
        ("fresh_replay_verification", replay_dir / "verification.json"),
        ("fresh_release_assessment", release_dir / "assessment.json"),
    ):
        hashes[label] = sha256_file(require_file(path))

    return dict(
        physical=dict(pairs=80, episodes=160, current=totals["current"], candidate=totals["candidate"],
                      gained=totals["gained"], lost=totals["lost"], extra_steps=totals["extra_steps"]),
        replay=fresh_replay, collect_seconds=collect_seconds, grading_replay_seconds=grading_seconds,
        hashes=hashes, release=fresh_release,
        non_outcome_case_metric_differences=len(case_metric_diffs),
        allowed_differences_observed=[
            "manifest.created", "manifest/receipt hashes over timestamped manifest and wall-timed raw",
            "case current/candidate wall_seconds and verification wall_seconds sums",
            "verification cases_sha256 / previous_grade_sha256 / release evidence.final derived from fresh cases",
        ],
    )


def _compare_feedback_cases(fresh_root, archive_root):
    diffs = []
    for name in FEEDBACK_BATCHES:
        fresh_rows = read_jsonl(require_file(fresh_root / name / "cases.jsonl"))
        archive_rows = read_jsonl(require_file(archive_root / name / "cases.jsonl"))
        if len(fresh_rows) != len(archive_rows):
            diffs.append(dict(batch=name, reason="case_count", fresh=len(fresh_rows), archive=len(archive_rows)))
            continue
        for i, (f, a) in enumerate(zip(fresh_rows, archive_rows)):
            keys = (f["seed"], f["phase"], f["name"], f["original"]["controlled"])
            akeys = (a["seed"], a["phase"], a["name"], a["original"]["controlled"])
            if keys != akeys or f["metrics"] != a["metrics"]:
                diffs.append(dict(batch=name, index=i, reason="metrics_or_identity"))
    return diffs


def run_reproduce(root, out_dir, progress=print):
    root = Path(root).resolve()
    out_dir = validate_new_output(out_dir, root)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t_start = perf_counter()
    out_dir.mkdir(parents=True)
    summary_path = out_dir / "summary.json"
    hashes = {}
    try:
        t0 = perf_counter()
        audit_summary = run_audit(root, out_dir / "audit", progress=progress)
        audit_seconds = perf_counter() - t0

        with project_cwd(root):
            t0 = perf_counter()
            generation_result = _run_39_fresh(root, out_dir, progress)
            generation_seconds = perf_counter() - t0

            import feedback_run
            t0 = perf_counter()
            feedback_dir = out_dir / "feedback"
            feedback_run.experiment(feedback_dir, run=True, physical=False)
            run_seconds = perf_counter() - t0
            t1 = perf_counter()
            feedback_run.experiment(feedback_dir, run=False, physical=False)
            verify_seconds = perf_counter() - t1

            archive_root = root / "results/phase4-1"
            assessment = read_json(feedback_dir / "assessment.json")
            versions = read_json(feedback_dir / "versions.json")
            outcome41 = verify_41_outcome(assessment, versions, expected_paths=read_json(archive_root / "versions.json")["paths"])
            costs_fresh = feedback_costs(feedback_dir)
            costs_archive = feedback_costs(archive_root)
            ensure(costs_fresh == costs_archive, "4.1 fresh physical budget/costs differ from archive")
            case_diffs = _compare_feedback_cases(feedback_dir, archive_root)
            ensure(not case_diffs, f"4.1 fresh case metrics differ from archive: {case_diffs[:3]}")

        archive_assessment_path = archive_root / "assessment.json"
        assessment_files = {
            "fresh_manifest": feedback_dir / "manifest.json",
            "fresh_versions": feedback_dir / "versions.json",
            "fresh_assessment": feedback_dir / "assessment.json",
            "archive_manifest": archive_root / "manifest.json",
            "archive_versions": archive_root / "versions.json",
            "archive_assessment": archive_assessment_path,
        }
        hashes["phase4_1"] = {k: sha256_file(v) for k, v in assessment_files.items()}
        assessment_byte_equal = (feedback_dir / "assessment.json").read_bytes() == archive_assessment_path.read_bytes()
        hashes["phase4_1"]["assessment_byte_equal"] = assessment_byte_equal
        hashes["phase3_9"] = generation_result["hashes"]
        hashes["audit_verified_files"] = {k: v["fresh_sha256"] for k, v in audit_summary["verified_file_hashes"].items()}

        summary = dict(
            schema="robot-arm-harness-reproduce-v1",
            mode="full_offline_physical_reproduction",
            passed=True,
            started_at=started_at,
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            elapsed_seconds=time.perf_counter() - t_start,
            stage_seconds=dict(audit=audit_seconds, phase3_9_fresh=generation_seconds,
                               phase4_1_run=run_seconds, phase4_1_verify=verify_seconds),
            environment=environment_info(root),
            physical_results=dict(phase3_9_final=generation_result, phase4_1=dict(outcome=outcome41, costs=costs_fresh)),
            api_cost=dict(api_calls=0, cost=0.0, currency="CNY", note="All physics and grading run locally offline."),
            hashes=hashes,
            archive_comparison=dict(
                phase3_9_per_case_outcomes_equal=True,
                phase3_9_release_compatible=True,
                phase4_1_assessment_byte_equal=assessment_byte_equal,
                phase4_1_case_metrics_equal=True,
                phase4_1_costs_equal=True,
            ),
            archive_difference_whitelist={
                "phase3_9": AUDIT_39_DIFFERENCE_WHITELIST,
                "phase4_1": [] if assessment_byte_equal else ["hash chain fields only if non-semantic serialization differs; semantic outcomes and costs verified equal"],
            },
        )
        write_json(summary_path, summary)
        progress(f"reproduce passed in {summary['elapsed_seconds']:.1f}s -> {summary_path}")
        return summary
    except Exception as exc:
        write_json(summary_path, dict(
            schema="robot-arm-harness-reproduce-v1", passed=False,
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            elapsed_seconds=time.perf_counter() - t_start,
            error=f"{type(exc).__name__}: {exc}",
            policy="Failed run recorded once; no score chasing, task edits, or threshold relaxation.",
        ))
        raise
