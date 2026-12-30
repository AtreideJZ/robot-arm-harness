"""Build the self-contained offline Robot Arm Harness v1.0 showcase page."""
from __future__ import annotations

import gzip
import hashlib
import html
import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
TITLE = "机械臂 Harness 如何从失败轨迹中改进自己"

SOURCE_PATHS = (
    "results/phase3-7-design/design.json",
    "results/phase3-7-grade/verification.json",
    "results/phase3-7-grade/cases.jsonl",
    "results/phase3-7-followup/verification.json",
    "results/phase3-8-profile/profile.json",
    "results/phase3-8-profile/decision.json",
    "results/phase3-8-candidate/candidate.json",
    "results/phase3-8-candidate/evaluation.json",
    "results/phase3-8-train-grade/verification.json",
    "results/phase3-8-train-grade/cases.jsonl",
    "results/phase3-8-validation-grade/verification.json",
    "results/phase3-8-validation-grade/cases.jsonl",
    "results/phase3-8-safety-validation/verification.json",
    "results/phase3-8-release/assessment.json",
    "results/phase3-9-rule/rule.json",
    "results/phase3-9-targeted-grade-v2/verification.json",
    "results/phase3-9-targeted-grade-v2/cases.jsonl",
    "results/phase3-9-targeted-design/design.json",
    "results/phase3-9-comparison-v2/comparison.json",
    "results/phase3-9-final-grade-v2/verification.json",
    "results/phase3-9-final-grade-v2/cases.jsonl",
    "results/phase3-9-final-design/design.json",
    "results/phase3-9-release-v2/assessment.json",
    "results/phase4-1/manifest.json",
    "results/phase4-1/final/verification.json",
    "results/phase4-1/final/design.json",
    "results/phase4-1/final/cases.jsonl",
    "results/phase4-1/final/audit.json",
    "results/phase4-1/assessment.json",
    "results/phase4-1/versions.json",
    "results/phase4-1/sensitivity.json",
    "results/phase4-1/recount.json",
    "results/phase4-1/r1-targeted/verification.json",
    "results/phase4-1/r1-targeted/audit.json",
    "results/phase4-1/r1-random/verification.json",
    "results/phase4-1/r1-random/audit.json",
    "results/phase4-1/r2-targeted/verification.json",
    "results/phase4-1/r2-targeted/audit.json",
    "results/phase4-1/r2-targeted/cases.jsonl",
    "results/phase4-1/r2-targeted/wave0-receipt.json",
    "results/phase4-1/r2-targeted/wave0.jsonl.gz",
    "results/phase4-1/r2-random/verification.json",
    "results/phase4-1/r2-random/audit.json",
    "results/phase4-1/r2-random/cases.jsonl",
    "results/phase3-4-release/assessment.json",
    "results/phase3-5-2-grade/verification.json",
)

TASK_LABELS = {
    "natural_hold": "1 自然持稳",
    "natural_place": "2 自然放置",
    "adjacent_AB": "3 短首段 AB",
    "adjacent_BA": "4 短首段 BA",
    "long_AB": "5 长首段 AB",
    "long_BA": "6 长首段 BA",
    "revise_place_A": "7 放置·A 后访",
    "revise_place_B": "8 放置·B 后访",
    "revise_hold_A": "9 持稳·A 后访",
    "revise_hold_B": "10 持稳·B 后访",
}

SHORT_TASK_LABELS = {
    "natural_hold": "自然持稳",
    "natural_place": "自然放置",
    "adjacent_AB": "短首段 AB",
    "adjacent_BA": "短首段 BA",
    "long_AB": "长首段 AB",
    "long_BA": "长首段 BA",
    "revise_place_A": "放置 · A 后访",
    "revise_place_B": "放置 · B 后访",
    "revise_hold_A": "持稳 · A 后访",
    "revise_hold_B": "持稳 · B 后访",
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ValueError(message)


class Evidence:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.blobs: dict[str, bytes] = {}
        self.shas: dict[str, str] = {}
        self.sizes: dict[str, int] = {}
        for rel in SOURCE_PATHS:
            path = self.root / rel
            if not path.is_file():
                raise FileNotFoundError(f"Missing evidence file: {path}")
            blob = path.read_bytes()
            self.blobs[rel] = blob
            self.shas[rel] = _sha(blob)
            self.sizes[rel] = len(blob)
        self._json: dict[str, object] = {}
        self._jsonl: dict[str, list[dict]] = {}

    def json(self, rel: str):
        if rel not in self._json:
            self._json[rel] = json.loads(self.blobs[rel].decode("utf-8"))
        return self._json[rel]

    def jsonl(self, rel: str) -> list[dict]:
        if rel not in self._jsonl:
            lines = self.blobs[rel].decode("utf-8").splitlines()
            self._jsonl[rel] = [json.loads(line) for line in lines if line.strip()]
        return self._jsonl[rel]

    def pin(self, rel: str, expected: str, label: str) -> None:
        _require(self.shas[rel] == expected, f"SHA256 mismatch for {label} ({rel})")

    def sources_manifest(self) -> list[dict]:
        return [
            {"path": rel, "sha256": self.shas[rel], "bytes": self.sizes[rel]}
            for rel in SOURCE_PATHS
        ]

    def ev_entry(self, rel: str, data, label: str) -> dict:
        return {"label": label, "path": rel, "sha256": self.shas[rel], "data": data}


def _paired_summary(rows: list[dict]) -> dict:
    cur = sum(1 for r in rows if r["current"]["success"])
    cand = sum(1 for r in rows if r["candidate"]["success"])
    gained = sum(1 for r in rows if r["candidate"]["success"] and not r["current"]["success"])
    lost = sum(1 for r in rows if r["current"]["success"] and not r["candidate"]["success"])
    extra = sum(r["candidate"]["steps"] - r["current"]["steps"] for r in rows)
    for r in rows:
        _require(r["gained"] == (r["candidate"]["success"] and not r["current"]["success"]),
                 "gained flag disagrees with per-case outcomes")
        _require(r["lost"] == (r["current"]["success"] and not r["candidate"]["success"]),
                 "lost flag disagrees with per-case outcomes")
        _require(r["extra_steps"] == r["candidate"]["steps"] - r["current"]["steps"],
                 "extra_steps disagrees with per-case steps")
    return {
        "instances": len(rows),
        "current": cur,
        "candidate": cand,
        "gained": gained,
        "lost": lost,
        "extra_steps": extra,
        "current_steps": sum(r["current"]["steps"] for r in rows),
        "candidate_steps": sum(r["candidate"]["steps"] for r in rows),
    }


def _paired_cells(rows: list[dict]) -> dict[str, dict]:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        key = f"{r['layout']['key']}/{r['layout']['arm']}"
        groups.setdefault(key, []).append(r)
    out = {}
    for key, rs in groups.items():
        s = _paired_summary(rs)
        out[key] = {
            "instances": len(rs),
            "current": s["current"],
            "candidate": s["candidate"],
            "gained": s["gained"],
            "lost": s["lost"],
            "extra_steps": s["extra_steps"],
            "mixed_baseline": 0 < s["current"] < len(rs),
        }
    return out


def _check_cells(actual: dict, expected_cells: dict) -> None:
    keys = set(actual) | set(expected_cells)
    fields = ("instances", "current", "candidate", "gained", "lost", "extra_steps", "mixed_baseline")
    zero = {f: False if f == "mixed_baseline" else 0 for f in fields}
    for k in keys:
        for f in fields:
            a = actual.get(k, zero)[f]
            b = expected_cells.get(k, zero)[f]
            _require(a == b, f"cell mismatch {k}.{f}: {a} != {b}")


def _check_totals(total: dict, summary: dict) -> None:
    for key, value in summary.items():
        if key in total:
            _require(total[key] == value, f"total mismatch on {key}: {total[key]} != {value}")


def _build_37(ev: Evidence) -> dict:
    design_rel = "results/phase3-7-design/design.json"
    grade_rel = "results/phase3-7-grade/verification.json"
    cases_rel = "results/phase3-7-grade/cases.jsonl"
    fu_rel = "results/phase3-7-followup/verification.json"

    design = ev.json(design_rel)
    grade = ev.json(grade_rel)
    cases = ev.jsonl(cases_rel)
    fu = ev.json(fu_rel)

    ev.pin(design_rel, grade["design_sha256"], "3.7 design pinned by grade")
    ev.pin(cases_rel, grade["cases_sha256"], "3.7 cases pinned by grade")
    ev.pin(design_rel, fu["design_sha256"], "3.7 design pinned by followup")
    ev.pin(grade_rel, fu["grade_sha256"], "3.7 grade pinned by followup")
    ev.pin(fu_rel, ev.json("results/phase3-8-profile/profile.json")["source"]["followup"], "followup pinned by profile")

    layouts = design["layouts"]
    _require(len(layouts) == 80 and len(cases) == 80, "3.7 must have 80 layouts and 80 graded cases")
    _require(len({l["seed"] for l in layouts}) == 80, "3.7 layout seeds must be unique")
    _require({l["seed"] for l in layouts} == {c["seed"] for c in cases}, "3.7 case seeds differ from design")

    case_by_seed = {c["seed"]: c for c in cases}
    matrix_in = {m["task_id"]: m for m in grade["matrix"]}
    _require(len(matrix_in) == 10 and sorted(matrix_in) == list(range(1, 11)), "3.7 matrix must have 10 tasks")

    cells: list[dict] = []
    task_summaries = []
    for task_id in range(1, 10 + 1):
        lay = [l for l in layouts if l["task_id"] == task_id]
        _require(len(lay) == 8, f"task {task_id} must have 8 instances")
        key = lay[0]["key"]
        m = matrix_in[task_id]
        _require(m["key"] == key and m["seeds"] == [l["seed"] for l in lay], f"task {task_id} seed order mismatch")
        outcomes = [bool(case_by_seed[s]["success"]) for s in m["seeds"]]
        score = sum(outcomes)
        _require(m["outcomes"] == outcomes and m["score"] == score, f"task {task_id} score mismatch")
        task_summaries.append({"task_id": task_id, "key": key, "label": SHORT_TASK_LABELS[key],
                              "score": score, "runs": len(outcomes)})
        for idx, (l, ok) in enumerate(zip(lay, outcomes)):
            c = case_by_seed[l["seed"]]
            _require(c["task_id"] == task_id and c["key"] == key, "case task metadata mismatch")
            anomaly = c.get("first_anomaly") or {}
            intent = (c.get("final_check") or {}).get("intent") or {}
            cells.append({
                "index": len(cells),
                "task_id": task_id,
                "task_label": SHORT_TASK_LABELS[key],
                "instance": idx + 1,
                "seed": l["seed"],
                "success": ok,
                "steps": c["steps"],
                "end_reason": c["end_reason"],
                "gate_reason": c.get("gate_reason"),
                "final_error_mm": round(c["final_error_m"] * 1000, 3),
                "initial_order": c["initial_order"],
                "final_order": c["final_order"],
                "required_order": c["required_order"],
                "revision_kind": c["revision_kind"],
                "visit_last": c["visit_last"],
                "checkpoint_compliant": c["checkpoint_compliant"],
                "carried_in_air": c["carried_in_air"],
                "drift_mm": round(anomaly["drift_m"] * 1000, 4) if anomaly.get("drift_m") is not None else None,
                "aperture_change_mm": (round(anomaly["aperture_change_m"] * 1000, 4)
                                       if anomaly.get("aperture_change_m") is not None else None),
                "intent_stage": intent.get("stage"),
                "stage": anomaly.get("stage"),
            })

    successes = sum(c["success"] for c in cells)
    failures = len(cells) - successes
    failed_seeds = [c["seed"] for c in cells if not c["success"]]
    all_pass_tasks = sum(1 for t in task_summaries if t["score"] == t["runs"])
    _require((len(cells), successes, failures) == (80, 76, 4), f"3.7 recomputed {successes}/80 != 76/80")
    _require(set(failed_seeds) == {7800707, 7801011, 7801062, 7801571}, "3.7 failed seeds mismatch")
    _require(all_pass_tasks == 8, "3.7 all-pass task count mismatch")

    total = grade["total"]
    _require(total["runs"] == 80 and total["successes"] == successes and total["base_successes"] == successes,
             "3.7 grade total successes mismatch")
    _require(total["checkpoint_compliant"] == sum(c["checkpoint_compliant"] for c in cases), "checkpoint sum mismatch")
    _require(total["carried_in_air"] == sum(c["carried_in_air"] for c in cases), "carried sum mismatch")
    _require(total["possible_slip_stops"] == 4 and total["endings"]["gate_blocked"] == 4
             and total["endings"]["plan_complete"] == 76, "3.7 endings mismatch")
    _require(total["control_steps"] == sum(c["steps"] for c in cases) and total["all_pass_tasks"] == all_pass_tasks,
             "3.7 steps or all_pass_tasks mismatch")
    _require(total["checkpoint_compliant"] == 80 and total["carried_in_air"] == 80
             and total["visit_last_compliant"] == 32, "3.7 compliance totals mismatch")

    _require(fu["blocked"] == 4 and fu["diagnostic_success"] == 4, "followup must succeed 4/4")
    fu_by_seed = {r["seed"]: r for r in fu["reports"]}
    _require(set(fu_by_seed) == set(failed_seeds), "followup reports do not cover exactly the 4 failures")
    for c in cells:
        if not c["success"]:
            rep = fu_by_seed[c["seed"]]
            _require(rep["task_success"] is False and rep["diagnostic_success"] is True,
                     "followup scope flag mismatch")
            _require(rep["blocked_after"] == c["steps"] and len(rep["fingers_during_lower"]) > 0
                     and all(x == 2 for x in rep["fingers_during_lower"]),
                     "followup stop step or two-finger flags mismatch")
            raw_drift_mm = case_by_seed[c["seed"]]["first_anomaly"]["drift_m"] * 1000
            _require(abs(rep["drift_at_stop_m"] * 1000 - raw_drift_mm) < 1e-9, "followup drift mismatch")
            c["followup"] = {
                "diagnostic_success": rep["diagnostic_success"],
                "final_error_mm": round(rep["final_error_m"] * 1000, 3),
                "blocked_after": rep["blocked_after"],
            }
            c["rejected_action"] = c["intent_stage"]
        else:
            c["followup"] = None
            c["rejected_action"] = None

    _require(fu["continuous_two_finger_lower"] == 4, "followup continuous two-finger count mismatch")
    target = next(c for c in cells if c["seed"] == 7801062)
    _require(target["steps"] == 66 and target["rejected_action"] == "release"
             and abs(target["drift_mm"] - 10.0743) < 1e-3, "7801062 evidence mismatch")

    return {
        "tasks": task_summaries,
        "cells": cells,
        "total": len(cells),
        "successes": successes,
        "failures": failures,
        "all_pass_tasks": all_pass_tasks,
        "failed_seeds": failed_seeds,
        "default_seed": 7801062,
        "checkpoint_compliant": total["checkpoint_compliant"],
        "carried_in_air": total["carried_in_air"],
        "visit_last_compliant": total["visit_last_compliant"],
        "control_steps": total["control_steps"],
        "requests": total["requests"],
        "mean_final_error_mm": round(total["mean_final_error_m"] * 1000, 3),
        "followup_success": fu["diagnostic_success"],
        "ev": {
            "matrix_grade": ev.ev_entry(grade_rel, {"total": grade["total"], "matrix": grade["matrix"]}, "3.7 正式判分与 10×8 矩阵"),
            "matrix_cases": {str(c["seed"]): case_by_seed[c["seed"]] for c in cells},
            "followup_37": ev.ev_entry(fu_rel, fu, "3.7 停机后的独立续跑核验"),
        },
    }


def _build_38(ev: Evidence, d37: dict) -> dict:
    cand_rel = "results/phase3-8-candidate/candidate.json"
    eval_rel = "results/phase3-8-candidate/evaluation.json"
    tr_v = "results/phase3-8-train-grade/verification.json"
    tr_c = "results/phase3-8-train-grade/cases.jsonl"
    va_v = "results/phase3-8-validation-grade/verification.json"
    va_c = "results/phase3-8-validation-grade/cases.jsonl"
    sa_rel = "results/phase3-8-safety-validation/verification.json"
    rel_rel = "results/phase3-8-release/assessment.json"
    prof_rel = "results/phase3-8-profile/profile.json"
    dec_rel = "results/phase3-8-profile/decision.json"

    a = ev.json(rel_rel)
    cand = ev.json(cand_rel)
    evl = ev.json(eval_rel)
    trg = ev.json(tr_v)
    vag = ev.json(va_v)
    saf = ev.json(sa_rel)
    prof = ev.json(prof_rel)
    dec = ev.json(dec_rel)

    ev.pin(cand_rel, a["evidence"]["candidate"], "3.8 candidate pinned by release")
    ev.pin(tr_v, a["evidence"]["train"], "3.8 train grade pinned by release")
    ev.pin(sa_rel, a["evidence"]["safety"], "3.8 safety pinned by release")
    ev.pin(va_v, a["evidence"]["validation"], "3.8 validation pinned by release")

    for v in (trg, vag):
        ev.pin(tr_c if v is trg else va_c, v["cases_sha256"], "3.8 cases pinned by grade")
        ev.pin(cand_rel, v["candidate_sha256"], "3.8 candidate sha in grade")
    ev.pin("results/phase3-7-grade/cases.jsonl", prof["source"]["cases"], "profile cases source")
    ev.pin("results/phase3-7-grade/verification.json", prof["source"]["grade"], "profile grade source")

    train_rows = ev.jsonl(tr_c)
    val_rows = ev.jsonl(va_c)
    tr_sum = _paired_summary(train_rows)
    va_sum = _paired_summary(val_rows)
    _check_totals(trg["total"], tr_sum)
    _check_totals(vag["total"], va_sum)
    _check_totals(a["totals"]["train"], tr_sum)
    _check_totals(a["totals"]["validation"], va_sum)

    _require((tr_sum["instances"], tr_sum["current"], tr_sum["candidate"], tr_sum["gained"], tr_sum["lost"]) == (80, 76, 80, 4, 0),
             "3.8 train paired summary mismatch")
    _require((va_sum["instances"], va_sum["current"], va_sum["candidate"], va_sum["gained"], va_sum["lost"]) == (80, 80, 80, 0, 0),
             "3.8 validation paired summary mismatch")
    _require(tr_sum["extra_steps"] == 44, "3.8 train extra_steps != 44")

    val_seeds = {r["layout"]["seed"] for r in val_rows}
    train_seeds = {r["layout"]["seed"] for r in train_rows}
    _require(len(val_seeds) == 80 and val_seeds.isdisjoint(train_seeds), "3.8 validation seeds overlap train")

    sel = cand["selected"]
    _require(sel["name"] == "axes_2mm" and sel["eligible"] is True
             and sel["config"]["kind"] == "axes" and sel["config"]["aperture_m"] == 0.002, "3.8 selected candidate mismatch")
    ev_rows = evl["rows"]
    ev_row = next((r for r in ev_rows if r["name"] == "axes_2mm"), None)
    _require(ev_row is not None and ev_row["config"] == sel["config"] and ev_row["train"] == sel["train"]
             and ev_row["development"] == sel["development"], "candidate.json differs from evaluation grid")
    elig = [r for r in ev_rows if r["eligible"]]
    _require(sel["name"] in {r["name"] for r in elig}, "selected candidate is not eligible in grid")
    best_late = min(r["development"]["candidate_late_missed"] for r in elig)
    _require(sel["development"]["candidate_late_missed"] == best_late, "selected candidate late/missed not minimal")
    _require(sel["train"]["current"] == 76 and sel["train"]["candidate"] == 80
             and sel["development"]["current_late_missed"] == 237
             and sel["development"]["candidate_late_missed"] == 53
             and sel["development"]["newly_late"] == 0, "candidate grid numbers mismatch")

    _require(saf["passed"] is True and saf["metrics"]["current_late_missed"] == 259
             and saf["metrics"]["candidate_late_missed"] == 58 and saf["metrics"]["newly_late"] == 0
             and saf["metrics"]["secure_false_stop"] == 0 and saf["metrics"]["common_n"] == 907
             and saf["metrics"]["all_loss_late_missed"] == 64, "3.8 independent safety metrics mismatch")
    _check_totals(a["totals"]["safety"], saf["metrics"])

    d = a["decision"]
    _require(d["action"] == "keep_original" and d["accepted"] is False and d["final_runs"] == 0
             and d["stable"] == "original", "3.8 release decision mismatch")
    _require(d["gates"] == {"train": True, "safety": True, "validation": False}, "3.8 release gates mismatch")
    _require("validation" in d["reasons"] and "final_not_authorized" in d["reasons"], "3.8 release reasons mismatch")
    _require(a["totals"]["final"] is None, "3.8 final totals must be unexecuted")

    _require(prof["selected"]["component"] == "lower_monitor" and prof["selected"]["failures"] == 4
             and prof["selected"]["independent_followup_success"] == 4, "profile selected component mismatch")
    _require(dec["selected_component"] == "lower_monitor" and dec["action"] == "evaluate_declared_monitor_candidates",
             "profile decision mismatch")
    _require(prof["dimensions"]["route_selection"] == {"total": 48, "compliant": 48}
             and prof["dimensions"]["precedence"] == {"total": 32, "compliant": 32}
             and prof["dimensions"]["carrying"] == {"total": 80, "compliant": 80}
             and prof["dimensions"]["terminal"] == {"total": 80, "successful": 76}
             and prof["dimensions"]["lower_gate"] == {"total": 80, "possible_slip_stops": 4}, "profile dimensions mismatch")

    train_by_seed = {r["layout"]["seed"]: r for r in train_rows}
    _require(train_by_seed and all(
        train_by_seed[c["seed"]]["current"]["success"] == c["success"]
        and train_by_seed[c["seed"]]["current"]["steps"] == c["steps"]
        for c in d37["cells"]), "3.8 train current arm does not match 3.7 baseline")

    cells_37 = d37["cells"]
    for c in cells_37:
        t = train_by_seed[c["seed"]]
        c["cand_success"] = bool(t["candidate"]["success"])
        c["cand_steps"] = t["candidate"]["steps"]
        c["cand_error_mm"] = round(t["candidate"]["final_error_m"] * 1000, 2)
        c["extra_steps"] = t["extra_steps"]

    safety_metrics = saf["metrics"]
    return {
        "candidate": sel["name"],
        "aperture_mm": sel["config"]["aperture_m"] * 1000,
        "train": tr_sum,
        "validation": va_sum,
        "safety": {
            "current_late_missed": safety_metrics["current_late_missed"],
            "candidate_late_missed": safety_metrics["candidate_late_missed"],
            "newly_late": safety_metrics["newly_late"],
            "newly_timely": safety_metrics["newly_timely"],
            "secure_false_stop": safety_metrics["secure_false_stop"],
            "all_loss_late_missed": safety_metrics["all_loss_late_missed"],
            "common_n": safety_metrics["common_n"],
        },
        "dev_late_missed": (sel["development"]["current_late_missed"], sel["development"]["candidate_late_missed"]),
        "decision": d["action"],
        "accepted": d["accepted"],
        "stable": d["stable"],
        "final_runs": d["final_runs"],
        "reasons": d["reasons"],
        "grid_rows": [
            {
                "name": r["name"],
                "train_cur": r["train"]["current"],
                "train_cand": r["train"]["candidate"],
                "secure_false_stop": r["development"]["secure_false_stop"],
                "late_missed": r["development"]["candidate_late_missed"],
                "newly_late": r["development"]["newly_late"],
                "newly_timely": r["development"]["newly_timely"],
                "eligible": bool(r["eligible"]),
            }
            for r in ev_rows
        ],
        "ev": {
            "release_38": ev.ev_entry(rel_rel, a, "3.8 版本决定 assessment.json"),
            "candidate_38": ev.ev_entry(cand_rel, cand, "3.8 入选候选 candidate.json"),
            "safety_38": ev.ev_entry(sa_rel, saf, "3.8 独立安全性验证"),
            "profile_38": ev.ev_entry(prof_rel, prof, "3.8 自动能力画像 profile.json"),
            "train_grade_38": ev.ev_entry(tr_v, {"total": trg["total"]}, "3.8 训练配对判分 total"),
            "val_grade_38": ev.ev_entry(va_v, {"total": vag["total"]}, "3.8 普通验证判分 total"),
        },
    }


def _build_39(ev: Evidence, d37: dict, d38: dict) -> dict:
    rule_rel = "results/phase3-9-rule/rule.json"
    comp_rel = "results/phase3-9-comparison-v2/comparison.json"
    fin_v = "results/phase3-9-final-grade-v2/verification.json"
    fin_c = "results/phase3-9-final-grade-v2/cases.jsonl"
    fin_d = "results/phase3-9-final-design/design.json"
    tar_v = "results/phase3-9-targeted-grade-v2/verification.json"
    tar_c = "results/phase3-9-targeted-grade-v2/cases.jsonl"
    tar_d = "results/phase3-9-targeted-design/design.json"
    rel_rel = "results/phase3-9-release-v2/assessment.json"
    va_v = "results/phase3-8-validation-grade/verification.json"
    va_c = "results/phase3-8-validation-grade/cases.jsonl"

    rule = ev.json(rule_rel)
    comp = ev.json(comp_rel)
    v = ev.json(fin_v)
    a = ev.json(rel_rel)
    tv = ev.json(tar_v)

    ev.pin(rule_rel, v["rule_sha256"], "3.9 rule pinned by final grade")
    ev.pin("results/phase3-7-grade/verification.json", rule["source_grade_sha256"], "rule train grade source")
    ev.pin("results/phase3-8-profile/profile.json", rule["source_profile_sha256"], "rule source profile")
    ev.pin(fin_d, v["design_sha256"], "3.9 final design")
    ev.pin(fin_c, v["cases_sha256"], "3.9 final cases")
    ev.pin("results/phase3-8-candidate/candidate.json", v["candidate_sha256"], "3.9 candidate config")
    ev.pin(va_v, comp["ordinary_sha256"], "3.9 ordinary arm pinned to 3.8 validation grade")
    ev.pin(tar_v, comp["targeted_sha256"], "3.9 targeted grade pinned by comparison")
    ev.pin(tar_d, tv["design_sha256"], "3.9 targeted design")
    ev.pin(tar_c, tv["cases_sha256"], "3.9 targeted cases")

    rows = ev.jsonl(fin_c)
    trows = ev.jsonl(tar_c)
    orows = ev.jsonl(va_c)
    fsum = _paired_summary(rows)
    tsum = _paired_summary(trows)
    osum = _paired_summary(orows)
    _check_totals(v["total"], fsum)
    _check_totals(tv["total"], tsum)
    _require((fsum["instances"], fsum["current"], fsum["candidate"], fsum["gained"], fsum["lost"], fsum["extra_steps"]) == (80, 69, 80, 11, 0, 124),
             f"3.9 final recompute mismatch: {fsum}")
    _require((fsum["current_steps"], fsum["candidate_steps"]) == (5876, 6000), "3.9 final steps mismatch")

    fcells = _paired_cells(rows)
    tcells = _paired_cells(trows)
    _check_cells(fcells, v["cells"])
    _check_cells(tcells, tv["cells"])
    mixed_final = sum(1 for c in fcells.values() if c["mixed_baseline"])
    mixed_tar = sum(1 for c in tcells.values() if c["mixed_baseline"])
    _require(mixed_final == 4 and v["discrimination"] == {
        "baseline_failures": 11, "mixed_cells": 4, "cells_with_gain": 4, "cells_with_loss": 0},
        "3.9 final discrimination mismatch")
    _require(mixed_tar == 4 and tv["discrimination"]["mixed_cells"] == 4, "3.9 targeted discrimination mismatch")
    _require(v["metric_fix"] and "actual cell" in v["metric_fix"], "3.9 v2 mixed-cell rule note missing")

    cmp_data = comp["comparison"]
    for key, recomputed, episodes in (
        ("targeted", tsum, 2 * len(trows)),
        ("ordinary", osum, 2 * len(orows)),
    ):
        block = cmp_data[key]
        expected = {
            "episodes": episodes,
            "baseline_failures": recomputed["instances"] - recomputed["current"],
            "mixed_cells": (sum(1 for c in _paired_cells(trows).values() if c["mixed_baseline"])
                            if key == "targeted" else 0),
            "gained": recomputed["gained"],
            "lost": recomputed["lost"],
            "extra_steps": recomputed["extra_steps"],
        }
        for f, val in expected.items():
            _require(block[f] == val, f"comparison {key}.{f}: {block[f]} != {val}")
    _check_cells(tcells, cmp_data["targeted_cells"])
    _require(cmp_data["ordinary"] == {
        "episodes": 160, "baseline_failures": 0, "mixed_cells": 0,
        "gained": 0, "lost": 0, "extra_steps": 0}, "ordinary comparison values mismatch")
    _require(cmp_data["targeted"] == {
        "episodes": 160, "baseline_failures": 11, "mixed_cells": 4,
        "gained": 11, "lost": 0, "extra_steps": 122}, "targeted comparison values mismatch")
    _require(comp["discriminative"] is True and comp["passed"] is True, "comparison gate not passed")

    fin_layouts = ev.json(fin_d)["layouts"]
    tar_layouts = ev.json(tar_d)["layouts"]
    fseeds = {l["seed"] for l in fin_layouts}
    tseeds = {l["seed"] for l in tar_layouts}
    vseeds = {r["layout"]["seed"] for r in orows}
    tr_seeds = {c["seed"] for c in d37["cells"]}
    _require(len(fseeds) == 80 and len(tseeds) == 80, "3.9 designs must have 80 unique seeds")
    _require(not (fseeds & tseeds or fseeds & vseeds or tseeds & vseeds or fseeds & tr_seeds or tseeds & tr_seeds),
             "3.9 final/targeted seeds overlap earlier batches")
    for lays in (fin_layouts, tar_layouts):
        arms: dict[str, int] = {}
        for l in lays:
            arms[l["arm"]] = arms.get(l["arm"], 0) + 1
        _require(arms == {"risk": 40, "contrast": 40}, f"risk/contrast quota mismatch: {arms}")

    sel_rule = rule["selected"]
    _require(sel_rule["feature"] == "west_x_leg_m2" and sel_rule["direction"] == "at_least", "3.9 rule feature mismatch")
    tp, fp, fn, tn = sel_rule["tp"], sel_rule["fp"], sel_rule["fn"], sel_rule["tn"]
    _require((tp, fp, fn, tn) == (4, 18, 0, 18) and tp + fp + fn + tn == 40, "3.9 rule confusion matrix mismatch")
    f1 = 2 * tp / (2 * tp + fp + fn)
    _require(abs(sel_rule["f1"] - f1) < 1e-12 and sel_rule["predicted"] == tp + fp == 22, "3.9 rule F1/predicted mismatch")

    _require(a["action"] == "accept_candidate_opt_in" and a["accepted"] is True
             and a["stable"] == "axes_2mm_opt_in" and a["final_runs"] == 80 and a["reasons"] == [], "3.9 release action mismatch")
    _check_totals(a["final"], fsum)
    _require(a["comparison"] == cmp_data, "release comparison differs from comparison.json")
    _require(a["evidence"]["final"] == ev.shas[fin_v] and a["evidence"]["comparison"] == ev.shas[comp_rel],
             "release v2 evidence hashes mismatch")
    _require(d38["candidate"] == "axes_2mm", "3.9 candidate differs from 3.8 selected candidate")

    r9800 = next(r for r in rows if r["layout"]["seed"] == 9800275)
    _require(r9800["current"]["success"] is False and r9800["current"]["steps"] == 64
             and r9800["candidate"]["success"] is True and r9800["candidate"]["steps"] == 75
             and r9800["gained"] is True and r9800["lost"] is False, "9800275 outcome mismatch")
    err_mm = round(r9800["candidate"]["final_error_m"] * 1000, 2)
    _require(abs(err_mm - 11.52) < 0.01, "9800275 final error mismatch")

    mixed_names = sorted(k for k, c in fcells.items() if c["mixed_baseline"])
    tar_mixed_names = sorted(k for k, c in tcells.items() if c["mixed_baseline"])

    return {
        "rule": {
            "feature": sel_rule["feature"],
            "direction": sel_rule["direction"],
            "threshold": sel_rule["threshold"],
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "f1": round(f1, 4),
            "predicted": sel_rule["predicted"],
            "evidence_scope": rule["evidence_scope"],
        },
        "comparison": cmp_data,
        "final": {
            **fsum,
            "baseline_failures": fsum["instances"] - fsum["current"],
            "mixed_cells": mixed_final,
            "current_wall": round(v["total"]["current_wall_seconds"], 3),
            "candidate_wall": round(v["total"]["candidate_wall_seconds"], 3),
        },
        "final_cells": [
            {"name": k, **fcells[k]} for k in sorted(fcells) if fcells[k]["instances"] > 0
        ],
        "mixed_names": mixed_names,
        "tar_mixed_names": tar_mixed_names,
        "action": a["action"],
        "accepted": a["accepted"],
        "stable": a["stable"],
        "final_runs": a["final_runs"],
        "opt_in_note": a["note"],
        "demo_case": {
            "seed": r9800["layout"]["seed"],
            "current_steps": r9800["current"]["steps"],
            "candidate_steps": r9800["candidate"]["steps"],
            "drift_mm": round(r9800["current"]["first_anomaly"]["drift_m"] * 1000, 3),
            "final_error_mm": err_mm,
            "arm": r9800["layout"]["arm"],
            "key": r9800["layout"]["key"],
        },
        "ev": {
            "rule_39": ev.ev_entry(rule_rel, {"schema": rule["schema"], "selected": rule["selected"],
                                              "evidence_scope": rule["evidence_scope"],
                                              "features": rule["features"]}, "3.9 出题风险规则 rule.json"),
            "comparison_39": ev.ev_entry(comp_rel, comp, "3.9 同预算普通/定向比较（v2）"),
            "release_39": ev.ev_entry(rel_rel, a, "3.9 版本决定 assessment.json（v2）"),
            "final_grade_39": ev.ev_entry(fin_v, {"total": v["total"], "discrimination": v["discrimination"],
                                                  "metric_fix": v["metric_fix"]}, "3.9 最终批判分摘要（v2）"),
            "demo_9800275": ev.ev_entry(fin_c, r9800, "起点 9800275 的逐例原始判分记录"),
        },
    }


def _build_41(ev: Evidence) -> dict:
    fin_c = "results/phase4-1/final/cases.jsonl"
    fin_v = "results/phase4-1/final/verification.json"
    fin_d = "results/phase4-1/final/design.json"
    a_rel = "results/phase4-1/assessment.json"
    ver_rel = "results/phase4-1/versions.json"
    sen_rel = "results/phase4-1/sensitivity.json"
    rec_rel = "results/phase4-1/recount.json"
    man_rel = "results/phase4-1/manifest.json"

    a = ev.json(a_rel)
    versions = ev.json(ver_rel)
    sen = ev.json(sen_rel)
    rec = ev.json(rec_rel)
    man = ev.json(man_rel)
    fv = ev.json(fin_v)

    ev.pin(fin_c, fv["cases"], "4.1 final cases")
    ev.pin(fin_d, fv["design"], "4.1 final design")
    ev.pin(ver_rel, a["versions"], "4.1 versions.json")
    ev.pin(man_rel, versions["manifest"], "4.1 manifest.json")
    ev.pin(a_rel, rec["decision"], "4.1 assessment pinned by recount")

    for b in ("r1-targeted", "r1-random", "r2-targeted", "r2-random", "final"):
        audit_rel = f"results/phase4-1/{b}/audit.json"
        ev.pin(audit_rel, a["proofs"][b], f"4.1 audit pinned by assessment proofs ({b})")
    for b in ("r1-targeted", "r1-random", "r2-targeted", "r2-random"):
        bv_rel = f"results/phase4-1/{b}/verification.json"
        bv = ev.json(bv_rel)
        _require(bv["design"] and bv["update"]["selected"] == rec["batches"][b]["selected"],
                 f"4.1 batch selected mismatch in {b}")

    rows = ev.jsonl(fin_c)
    _require(len(rows) == 240, "4.1 final cases.jsonl must have 240 rows (120 starts x 2 phases)")
    phases = {ph: [r for r in rows if r["phase"] == ph] for ph in (0, 38)}
    seeds_by_ph = {ph: {r["seed"] for r in rs} for ph, rs in phases.items()}
    _require(len(phases[0]) == 120 and len(phases[38]) == 120
             and len(seeds_by_ph[0]) == 120 and seeds_by_ph[0] == seeds_by_ph[38],
             "4.1 phases do not share the same 120 starts")
    _require(len(seeds_by_ph[0]) == len(ev.json(fin_d)["layouts"]), "final design layouts count mismatch")

    policies = ["base", "all", "25.0", "25.0+stop"]
    policy_labels = {
        "base": "初版 layered（分层复查）",
        "all": "上一阶段 inspect_all（全查）",
        "25.0": "第一轮 25.0 mm",
        "25.0+stop": "第二轮 25.0 mm + 停机取证",
    }
    recomputed: dict = {}
    for ver in policies:
        recomputed[ver] = {}
        for ph in (0, 38):
            rs = phases[ph]
            ctrl = sum(1 for r in rs if r["metrics"][ver]["controlled"])
            steps_entries = sum(len(r["metrics"][ver]["steps"]) for r in rs)
            executions = len(rs) + steps_entries
            reads = sum(r["metrics"][ver]["reads"] for r in rs)
            recomputed[ver][str(ph)] = {
                "n": len(rs), "controlled": ctrl, "executions": executions, "reads": reads,
            }
            st = rec["batches"]["final"]["stats"][ver][str(ph)]
            for f in ("n", "controlled", "executions", "reads"):
                _require(st[f] == recomputed[ver][str(ph)][f], f"recount mismatch {ver}/{ph}/{f}")

    # Verify paired increments and losses directly per seed for r1/r2 and vs inspect_all.
    by_key = {(r["seed"], r["phase"]): r for r in rows}
    pair_gains = {}
    for new_v, old_v in (("25.0", "base"), ("25.0+stop", "25.0"), ("25.0+stop", "all"), ("25.0+stop", "base")):
        for ph in (0, 38):
            gains = sum(1 for s in seeds_by_ph[0]
                        if by_key[(s, ph)]["metrics"][new_v]["controlled"]
                        and not by_key[(s, ph)]["metrics"][old_v]["controlled"])
            losses = sum(1 for s in seeds_by_ph[0]
                         if by_key[(s, ph)]["metrics"][old_v]["controlled"]
                         and not by_key[(s, ph)]["metrics"][new_v]["controlled"])
            pair_gains[f"{new_v}|{old_v}|{ph}"] = (gains, losses)
    _require(pair_gains["25.0|base|0"] == (15, 0) and pair_gains["25.0|base|38"] == (15, 0)
             and pair_gains["25.0+stop|25.0|0"] == (11, 0) and pair_gains["25.0+stop|25.0|38"] == (11, 0)
             and pair_gains["25.0+stop|all|0"] == (11, 0) and pair_gains["25.0+stop|all|38"] == (11, 0)
             and pair_gains["25.0+stop|base|0"] == (26, 0), "4.1 paired gains/losses mismatch")

    m_t = a["arms"]["targeted"]["measures"]
    m_r = a["arms"]["random"]["measures"]
    for meas in (m_t, m_r):
        for view in ("0", "38"):
            for key, ver, exp_before, exp_ctrl, exp_gain in (
                ("r1", "25.0", 94, 109, 15),
                ("r2", "25.0+stop", 109, 120, 11),
            ):
                mm = meas[key][view]
                _require(mm["before"] == exp_before and mm["controlled"] == exp_ctrl
                         and mm["gained"] == exp_gain and mm["lost"] == 0 and mm["n"] == 120,
                         f"assessment {key}/{view} measures mismatch")
                _require(mm["controlled"] == recomputed[ver][view]["controlled"]
                         and mm["executions"] == recomputed[ver][view]["executions"]
                         and mm["reads"] == recomputed[ver][view]["reads"], f"assessment cost mismatch {key}/{view}")
            ov = meas["overall"][view]
            _require(ov["controlled"] == 120 and ov["before"] == 94 and ov["executions"] == 290, "overall measures mismatch")

    _require(a["winners"] == ["tie", "tie"] and a["defaults_changed"] is False, "4.1 winners must be tie/tie and defaults unchanged")
    _require(a["arms"]["targeted"]["versions"] == ["25.0", "25.0+stop"]
             and a["arms"]["random"]["versions"] == ["25.0", "25.0+stop"]
             and a["arms"]["targeted"]["opt_in"] is True and a["arms"]["random"]["opt_in"] is True, "4.1 arms versions mismatch")
    _require(versions["paths"] == {"targeted": ["25.0", "25.0+stop"], "random": ["25.0", "25.0+stop"]}
             and rec["paths"] == versions["paths"], "versions paths mismatch")

    orig_succ = {ph: sum(1 for r in phases[ph] if r["original"]["success"]) for ph in (0, 38)}
    orig_ctrl = {ph: sum(1 for r in phases[ph] if r["original"]["controlled"]) for ph in (0, 38)}
    orig_reads = {ph: sum(r["original"]["reads"] for r in phases[ph]) for ph in (0, 38)}
    _require(orig_succ == {0: 109, 38: 109} and orig_ctrl == {0: 70, 38: 70} and orig_reads == {0: 2094, 38: 2094},
             "4.1 original-round metrics mismatch")

    cuts = man["cuts"]
    _require(abs(cuts["25.0"] - 25.0) < 1e-12 and abs(cuts["base"] - 25.805321487325443) < 1e-9, "4.1 cuts mismatch")
    ex_rows = [r for r in rows if r["seed"] == 13600000]
    _require(len(ex_rows) == 2 and all(abs(r["mm"] - ex_rows[0]["mm"]) < 1e-12 for r in ex_rows), "13600000 example mismatch")
    ex0 = next(r for r in ex_rows if r["phase"] == 0)
    _require(round(ex0["mm"], 3) == 25.603 and ex0["contacts"] == [2, 2, 2, 2, 0]
             and 25.0 < ex0["mm"] < cuts["base"] and ex0["metrics"]["base"]["controlled"] is False
             and ex0["metrics"]["25.0"]["controlled"] is True, "13600000 thresholds/contacts mismatch")

    _require(rec["physical"] == sum(rec["batches"][b]["physical"] for b in rec["batches"]) == 1560, "4.1 physical budget sum mismatch")
    _require(rec["prefixes"] == sum(rec["batches"][b]["prefix"] for b in rec["batches"]) == 240, "4.1 prefix sum mismatch")
    _require(rec["excluded_next"] == len(man["excluded_next"]) == 2536, "4.1 excluded_next mismatch")

    r1l = {x["seed"] for x in man["layouts"]["r1"]}
    r2l = {x["seed"] for x in man["layouts"]["r2"]}
    rfl = {x["seed"] for x in man["layouts"]["final"]}
    _require((len(r1l), len(r2l), len(rfl)) == (80, 80, 120) and not (r1l & r2l or r1l & rfl or r2l & rfl),
             "4.1 batch layouts must be disjoint 80/80/120")

    batch_meta = [
        ("r1-targeted", "第一轮 · 定向组", "25.0", "25.0 mm", 47, 66, 19),
        ("r1-random", "第一轮 · 随机组", "25.0", "25.0 mm", 68, 75, 7),
        ("r2-targeted", "第二轮 · 定向组", "25.0+stop", "25.0 mm + 停机取证", 39, 79, 40),
        ("r2-random", "第二轮 · 随机组", "25.0+stop", "25.0 mm + 停机取证", 73, 79, 6),
    ]
    batches = []
    for bkey, label, sel_key, sel_label, exp_b, exp_c, exp_g in batch_meta:
        st = rec["batches"][bkey]
        s0 = st["stats"][sel_key]["0"]
        _require(st["selected"] == sel_key and s0["before"] == exp_b and s0["controlled"] == exp_c
                 and s0["controlled"] - s0["before"] == exp_g and s0["lost"] == 0, f"training batch {bkey} stats mismatch")
        _require(st["stats"][sel_key]["0"]["controlled"] - st["stats"][sel_key]["0"]["before"] == exp_g, "batch gain mismatch")
        _require(rec["batches"][bkey]["physical"] == 280, f"{bkey} physical executions != 280")
        if bkey.startswith("r1"):
            bst = st["stats"]["base+stop"]["0"]
            _require(bst["controlled"] - bst["before"] == (14 if bkey.endswith("targeted") else 5),
                     "base+stop comparison mismatch")
        batches.append({
            "key": bkey, "label": label, "selected": sel_key, "selected_label": sel_label,
            "before": exp_b, "after": exp_c, "gained": exp_g, "lost": 0, "physical": 280,
            "base_stop_gain": (st["stats"]["base+stop"]["0"]["controlled"] - st["stats"]["base+stop"]["0"]["before"])
            if bkey.startswith("r1") else None,
        })

    sens_rows = []
    for arm_key, arm_label in (("targeted", "定向组"), ("random", "随机组")):
        r1, r2 = sen[arm_key][0], sen[arm_key][1]
        _require(r1["original"]["selected"] == "25.0" and r1["without_opened"]["selected"] == "base+stop"
                 and r2["original"]["selected"] == "25.0+stop" and r2["without_gate_stop"]["selected"] == "25.0"
                 and r1["no_feedback"]["selected"] == "base" and r2["no_feedback"]["selected"] == "25.0"
                 and r1["no_feedback"]["n"] == 0 and r2["no_feedback"]["n"] == 0,
                 f"sensitivity selections mismatch for {arm_key}")
        sens_rows.append({
            "arm": arm_label,
            "r1_orig": r1["original"]["selected"], "r1_wo_open": r1["without_opened"]["selected"],
            "r1_wo_open_n": r1["without_opened"]["n"],
            "r2_orig": r2["original"]["selected"], "r2_wo_stop": r2["without_gate_stop"]["selected"],
            "r1_no_fb": r1["no_feedback"]["selected"], "r2_no_fb": r2["no_feedback"]["selected"],
        })

    r2t_c = "results/phase4-1/r2-targeted/cases.jsonl"
    r2r_c = "results/phase4-1/r2-random/cases.jsonl"
    for c_rel in (r2t_c, r2r_c):
        ev.pin(c_rel, ev.json(c_rel.replace("cases.jsonl", "verification.json"))["cases"], "r2 cases pinned")
        rrows = [r for r in ev.jsonl(c_rel) if r["seed"] == 13400126]
        _require(len(rrows) == 2 and {r["phase"] for r in rrows} == {0, 38}, "13400126 must have 2 phase rows per arm")
        for r in rrows:
            _require(r["name"] == "clean" and r["contacts"] == [2, 2, 2, 2, 2], "13400126 clean/contacts mismatch")
            o = r["original"]
            _require(o["stopped"] is True and o["steps"] == 66 and o["released"] is False
                     and o["success"] is False and o["controlled"] is False, "13400126 original stop mismatch")
            rec25 = r["records"]["25.0+stop"]
            _require(rec25["receipt"]["mismatch"] is False and rec25["path"] == "stop"
                     and r["metrics"]["25.0+stop"]["controlled"] is False, "13400126 stop-forensics mismatch")

    receipt = ev.json("results/phase4-1/r2-targeted/wave0-receipt.json")
    ev.pin("results/phase4-1/r2-targeted/wave0.jsonl.gz", receipt["raw"], "r2-targeted wave0 raw")
    _require(receipt["count"] == 80, "wave0 count mismatch")
    drift_mm = None
    ap_change_mm = None
    intent_stage = None
    gate_reason = None
    with gzip.open(ev.root / "results/phase4-1/r2-targeted/wave0.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            obj = json.loads(line)
            if obj.get("seed") == 13400126:
                checks = obj["runs"]["clean"]["none"]["checks"]
                last = checks[-1]
                _require(last["env_step"] == 66 and last["gate"]["allow"] is False, "13400126 raw last check mismatch")
                gate_reason = last["gate"]["reason"]
                intent_stage = last["intent"]["stage"]
                drift_mm = last["monitor"]["drift_m"] * 1000
                ap_change_mm = last["monitor"]["aperture_change_m"] * 1000
                break
    _require(gate_reason == "possible_slip" and intent_stage == "release" and drift_mm is not None
             and round(drift_mm, 3) == 10.059 and abs(ap_change_mm) < 15.0, "13400126 raw monitor fields mismatch")

    counter_raw = [r for r in ev.jsonl(r2t_c) if r["seed"] == 13400126]
    ex0_raw = ex0

    cost_rows = []
    for ver in policies:
        c0 = recomputed[ver]["0"]
        c38 = recomputed[ver]["38"]
        cost_rows.append({
            "key": ver, "label": policy_labels[ver],
            "ctrl": c0["controlled"], "executions": c0["executions"],
            "reads0": c0["reads"], "reads38": c38["reads"],
            "exec_vs_all": c0["executions"] - recomputed["all"]["0"]["executions"],
            "reads0_vs_all": c0["reads"] - recomputed["all"]["0"]["reads"],
            "reads38_vs_all": c38["reads"] - recomputed["all"]["38"]["reads"],
        })

    return {
        "paths": versions["paths"],
        "winners": a["winners"],
        "defaults_changed": a["defaults_changed"],
        "opt_in": True,
        "shared_starts": 120,
        "rows_count": 240,
        "original_success": orig_succ[0],
        "original_controlled": orig_ctrl[0],
        "original_reads": orig_reads[0],
        "cost_rows": cost_rows,
        "cuts": {"base": round(cuts["base"], 3), "25.0": 25.0},
        "example_13600000": {
            "seed": 13600000, "mm": round(ex0["mm"], 3), "contacts": ex0["contacts"],
            "base_cut": round(cuts["base"], 3), "cut": 25.0,
        },
        "batches": batches,
        "sensitivity": sens_rows,
        "budget": {"physical": rec["physical"], "prefixes": rec["prefixes"], "excluded_next": rec["excluded_next"]},
        "counterexample": {
            "seed": 13400126,
            "step": 66,
            "drift_mm": round(drift_mm, 3),
            "ap_change_mm": round(ap_change_mm, 3),
            "gate_reason": gate_reason,
            "intent_stage": intent_stage,
            "contacts": [2, 2, 2, 2, 2],
        },
        "ev": {
            "assessment_41": ev.ev_entry(a_rel, a, "4.1 验收决定 assessment.json"),
            "versions_41": ev.ev_entry(ver_rel, versions, "4.1 两轮所选版本 versions.json"),
            "recount_41_final": ev.ev_entry(rec_rel, {"final_stats": rec["batches"]["final"]["stats"],
                                                      "physical": rec["physical"], "prefixes": rec["prefixes"],
                                                      "excluded_next": rec["excluded_next"]}, "4.1 独立复算 recount.json 摘要"),
            "sensitivity_41": ev.ev_entry(sen_rel, sen, "4.1 删减反馈事后分析 sensitivity.json"),
            "counterexample_13400126": {
                "label": "反例起点 13400126 的两视角判分与原始停机步（phase 0 / 38 为同一起点）",
                "path": r2t_c,
                "sha256": ev.shas[r2t_c],
                "data": {"cases_phase_0_38": counter_raw,
                         "raw_stop_check": {"env_step": 66, "gate_reason": gate_reason,
                                            "intent_stage": intent_stage, "drift_m": drift_mm / 1000,
                                            "aperture_change_m": ap_change_mm / 1000}},
            },
            "example_13600000": ev.ev_entry(fin_c, ex0_raw, "共同验收起点 13600000 原始记录（phase 0）"),
        },
    }


def _build_limits(ev: Evidence) -> dict:
    rel34 = "results/phase3-4-release/assessment.json"
    ver352 = "results/phase3-5-2-grade/verification.json"
    a = ev.json(rel34)
    v = ev.json(ver352)

    h = a["holdout"]
    _require(h["passed"] is False and "no_advantage_vs_greedy" in h["reasons"], "3.4 holdout must fail")
    _require(h["success"] == {"empty": 128, "neutral": 128, "greedy": 136, "candidate": 133}, "3.4 holdout success mismatch")
    rollbacks = [e for e in a["events"] if e.get("action") == "rollback"]
    _require(rollbacks and all(e["after"] == a["rule"]["incumbent"] for e in rollbacks), "3.4 rollback event mismatch")

    o66 = v["by_fixture"]["open_66"]
    _require(o66["n"] == 64 and v["active"] == 64, "3.5.2 open_66 n mismatch")
    keep_c, stop_c, close_c = (o66["keep"]["controlled"], o66["stop"]["controlled"], o66["close"]["controlled"])
    known2_c = o66["known_2"]["controlled"]
    _require((keep_c, stop_c, close_c) == (0, 0, 0) and known2_c == 64, "3.5.2 controlled numbers mismatch")

    return {
        "r34": {
            "empty": h["success"]["empty"], "neutral": h["success"]["neutral"],
            "candidate": h["success"]["candidate"], "greedy": h["success"]["greedy"],
            "reason": h["reasons"][0], "from_version": rollbacks[-1]["before"],
            "to_version": rollbacks[-1]["after"], "incumbent": a["rule"]["incumbent"],
        },
        "s352": {
            "n": o66["n"], "keep_controlled": keep_c, "stop_controlled": stop_c,
            "close_controlled": close_c, "known2_controlled": known2_c,
        },
        "ev": {
            "rollback_34": ev.ev_entry(rel34, {"holdout": h, "events": a["events"], "rule": a["rule"]},
                                       "3.4 路线经验留出验收与回滚记录"),
            "slip_352": ev.ev_entry(ver352, {"active": v["active"], "open_66": o66}, "3.5.2 持续松爪干预判分 open_66"),
        },
    }


def build_data(evidence_root: Path | str | None = None) -> dict:
    ev = Evidence(Path(evidence_root) if evidence_root is not None else ROOT)
    d37 = _build_37(ev)
    d38 = _build_38(ev, d37)
    d39 = _build_39(ev, d37, d38)
    d41 = _build_41(ev)
    lim = _build_limits(ev)

    evidence = {}
    for part in (d37, d38, d39, d41, lim):
        for k, v in part.pop("ev").items():
            _require(k not in evidence, f"duplicate evidence key {k}")
            evidence[k] = v
    matrix_cases = evidence.pop("matrix_cases")

    cells_out = []
    for c in d37["cells"]:
        entry = dict(c)
        entry["raw"] = matrix_cases[str(c["seed"])]
        cells_out.append(entry)
    d37["cells"] = cells_out

    data_summary = {
        "matrix": {
            "total": d37["total"], "successes": d37["successes"], "failures": d37["failures"],
            "all_pass_tasks": d37["all_pass_tasks"], "failed_seeds": d37["failed_seeds"],
            "default_seed": d37["default_seed"],
        },
        "v38": {
            "candidate": d38["candidate"], "train": [d38["train"]["current"], d38["train"]["candidate"]],
            "validation": [d38["validation"]["current"], d38["validation"]["candidate"]],
            "decision": d38["decision"], "accepted": d38["accepted"], "final_runs": d38["final_runs"],
        },
        "v39": {
            "action": d39["action"], "accepted": d39["accepted"], "final_runs": d39["final_runs"],
            "final_current": d39["final"]["current"], "final_candidate": d39["final"]["candidate"],
            "gained": d39["final"]["gained"], "lost": d39["final"]["lost"],
            "extra_steps": d39["final"]["extra_steps"],
            "comparison_ordinary_baseline_failures": d39["comparison"]["ordinary"]["baseline_failures"],
            "comparison_targeted_baseline_failures": d39["comparison"]["targeted"]["baseline_failures"],
        },
        "v41": {
            "controlled_curve": [r for r in (d41["cost_rows"][0]["ctrl"], d41["cost_rows"][2]["ctrl"], d41["cost_rows"][3]["ctrl"])],
            "winners": d41["winners"], "shared_starts": d41["shared_starts"],
            "versions_targeted": d41["paths"]["targeted"], "versions_random": d41["paths"]["random"],
            "defaults_changed": d41["defaults_changed"], "counterexample_seed": d41["counterexample"]["seed"],
        },
        "v34": {"decision": "rollback", "candidate_success": lim["r34"]["candidate"], "greedy_success": lim["r34"]["greedy"]},
    }

    sources = ev.sources_manifest()
    return {
        "title": TITLE,
        "matrix": d37,
        "v38": d38,
        "v39": d39,
        "v41": d41,
        "limits": lim,
        "evidence": evidence,
        "sources": sources,
        "data_summary": data_summary,
    }


def _esc(s) -> str:
    return html.escape(str(s), quote=True)


def _render_cell_detail(cell: dict) -> str:
    if cell["success"]:
        verdict = '<span class="pill ok">原版通过</span>'
        status_p = (f"<p><b>原版执行结果</b>：第 {cell['steps']} 步完成任务，终态误差 "
                    f"{cell['final_error_mm']:.3f} mm；结局 <code>{_esc(cell['end_reason'])}</code>。</p>")
        role = "<p class=\"sub\">这条成功实例同时用于反事实对照，检查候选是否把原本能完成的题改坏（退化检查）。</p>"
    else:
        verdict = '<span class="pill bad">原版下放被拦</span>'
        drift = f"{cell['drift_mm']:.3f}"
        ap = f"{cell['aperture_change_mm']:.3f}" if cell["aperture_change_mm"] is not None else "—"
        act = cell["rejected_action"] or "下一动作"
        status_p = (f"<p><b>原版执行结果</b>：第 {cell['steps']} 步在 <code>{_esc(cell['stage'])}</code> 阶段触发 "
                    f"<code>{_esc(cell['gate_reason'])}</code>，相对偏移 <b>{drift} mm</b> 越过 10 mm 警戒线，"
                    f"夹爪开度变化 {ap} mm（未达 15 mm 判据），门禁拒绝了 <code>{_esc(act)}</code> 动作并停机，"
                    f"终点误差 {cell['final_error_mm']:.3f} mm。</p>")
        fu = cell["followup"]
        role = (f"<p><b>独立续跑证据</b>：另开仿真精确重放到停机点后继续原放置技能，持续双指夹持，"
                f"最终完成放置、误差 <b>{fu['final_error_mm']:.3f} mm</b>。这支持“误拦”解释，"
                f"但属于反事实随访，<b>不补记正式成绩</b>，该实例正式结果仍是失败。</p>")

    cand_status = (f"第 {cell['cand_steps']} 步完成，终点误差 {cell['cand_error_mm']:.2f} mm"
                   f"（额外控制步 +{cell['extra_steps']}）")
    cand_block = f"<p><b>axes_2mm 候选（另跑同起点）</b>：{_esc(cand_status)}。</p>"
    revision = ""
    if cell["visit_last"]:
        revision = f"临时要求 <code>{_esc(cell['visit_last'])}</code> 后访（{cell['revision_kind']}）。"
    return (
        f'<div class="stage">{_esc(cell["task_label"])} · 第 {cell["task_id"]} 题第 {cell["instance"]} 格</div>'
        f'<h3>起点 {cell["seed"]} {verdict}</h3>'
        f'<p>访问顺序 {cell["initial_order"]} → {cell["final_order"]}（要求 {cell["required_order"]}）。'
        f'两站合规：{"是" if cell["checkpoint_compliant"] else "否"}；搬运全程持物：{"是" if cell["carried_in_air"] else "否"}。{revision}</p>'
        f'{status_p}{cand_block}{role}'
        f'<div class="btn-row"><button type="button" class="btn small ev-open" data-case-seed="{cell["seed"]}">查看该例完整判分 JSON</button></div>'
    )


def _matrix_html(m: dict) -> str:
    parts = []
    for t in m["tasks"]:
        parts.append(f'<div class="m-label">{_esc(TASK_LABELS[t["key"]])}</div>')
        row_cells = [c for c in m["cells"] if c["task_id"] == t["task_id"]]
        for c in row_cells:
            cls = "cell" + (" miss" if not c["success"] else "")
            selected = c["seed"] == m["default_seed"]
            if selected:
                cls += " selected"
            glyph = "✓" if c["success"] else "×"
            label = f"{c['task_label']} 第 {c['instance']} 格，起点 {c['seed']}，{'通过' if c['success'] else '原版停机'}"
            parts.append(
                f'<button type="button" class="{cls}" data-seed="{c["seed"]}" data-index="{c["index"]}" '
                f'aria-pressed="{"true" if selected else "false"}" aria-label="{_esc(label)}" '
                f'title="{_esc(label)}">{glyph}</button>'
            )
    return "\n".join(parts)


def _section_38(d: dict) -> str:
    t, v, s = d["train"], d["validation"], d["safety"]
    rows_html = "".join(
        f"<tr><td><code>{_esc(r['name'])}</code></td><td>{r['train_cur']}→{r['train_cand']}</td>"
        f"<td>{r['secure_false_stop']}</td><td>{r['late_missed']}</td><td>{r['newly_late']}</td>"
        f"<td>{'入选（取最大开度阈值 2 mm）' if r['name'] == 'axes_2mm' else ('符合条件但未排第一' if r['eligible'] else '拒绝')}</td></tr>"
        for r in d["grid_rows"]
    )
    return f"""
<div class="cards-3">
  <div class="card"><div class="stage">① 相同训练实例（3.7 题单）</div><div class="big-num">{t['current']} → {t['candidate']} / {t['instances']}</div>
  <p>分方向偏移（水平 12 mm、竖直 4 mm）加夹爪开度阈值 <code>{_esc(d['candidate'])}</code>（开度提示 {_esc(d['aperture_mm'])} mm）。挽回 {t['gained']} 次、失去 {t['lost']} 次，候选多执行 {t['extra_steps']} 个控制步。</p></div>
  <div class="card warn"><div class="stage">② 普通验证（80 个新实例）</div><div class="big-num">{v['current']} → {v['candidate']} / {v['instances']}</div>
  <p>原版本来就全对：新增 {v['gained']}、失去 {v['lost']}。虽然独立安全性验证通过（共同窗口迟报/未报 {s['current_late_missed']} → {s['candidate_late_missed']}、原先及时转迟/漏 {s['newly_late']}、持稳组误拦 {s['secure_false_stop']}），任务层面没有增益。</p></div>
  <div class="card dark" id="v38-decision"><div class="stage">③ 冻结版本决定</div><div class="big-num">keep_original</div>
  <p>决定：<code>decision.action = "keep_original"</code>，接受 <code>accepted = false</code>，原因 <code>{_esc(', '.join(d['reasons']))}</code>，保留原版 <code>stable = "{_esc(d['stable'])}"</code>。<b>最终测试运行 0 次</b>（<code>final_runs = {d['final_runs']}</code>，final 题单未打开）。</p></div>
</div>
<p class="sub">安全边界也要一起读：独立安全性批全量脱离中仍有 {s['all_loss_late_missed']} 次迟报（观测空窗未消失），候选不能被描述成“完全保护”。</p>
<details class="fold"><summary>展开 3.8 候选网格（自动排序规则：共同迟报/未报最少 → 新增及时最多 → 开度阈值较大）</summary>
<div class="table-wrap"><table><thead><tr><th>候选</th><th>训练</th><th>持稳误拦</th><th>共同迟报/未报</th><th>原先及时转迟/漏</th><th>判定</th></tr></thead>
<tbody>{rows_html}</tbody></table></div>
</details>
<div class="btn-row"><button type="button" class="btn ev-btn" data-ev="profile_38">原始证据：能力画像</button>
<button type="button" class="btn ev-btn" data-ev="candidate_38">原始证据：入选候选</button>
<button type="button" class="btn ev-btn" data-ev="release_38">原始证据：keep_original 决定</button>
<button type="button" class="btn ev-btn" data-ev="safety_38">原始证据：独立安全性</button></div>
"""


def _section_39(d: dict) -> str:
    r, cmp_o, cmp_t = d["rule"], d["comparison"]["ordinary"], d["comparison"]["targeted"]
    f = d["final"]
    demo = d["demo_case"]
    fcells = "".join(
        f"<tr><td><code>{_esc(c['name'])}</code></td><td>{c['instances']}</td><td>{c['current']}/{c['instances']}</td>"
        f"<td>{c['candidate']}/{c['instances']}</td><td>{c['gained']}</td><td>{'混合组' if c['mixed_baseline'] else '非混合组'}</td></tr>"
        for c in d["final_cells"]
    )
    return f"""
<div class="panel">
  <div class="stage">第 1 步 · 只读 3.7 训练证据学出的几何风险规则</div>
  <pre class="formula">{_esc(r['feature'])} = 首段向西位移 × 首段长度（m²）
风险侧：{_esc(r['feature'])} {_esc('≥' if r['direction'] == 'at_least' else r['direction'])} {r['threshold']!r}</pre>
  <p>该阈值在 40 个自由桌面训练实例中覆盖全部 {r['tp']} 次误拦，另有 {r['fp']} 个未停机实例被划入风险侧：预测 {r['predicted']} 个（TP {r['tp']} / FP {r['fp']} / FN {r['fn']} / TN {r['tn']}），F1 = {r['f1']}。F1 只用于给规则排序，<b>不是任务成功率</b>。出题输入只用公开复位坐标、固定检查点与路线顺序（{d['rule']['evidence_scope']}），最终批为 40 个风险 + 40 个近边界外侧实例。</p>
</div>
<div class="table-wrap" style="margin-top:14px"><table>
<thead><tr><th>同预算出题对照</th><th>原版 + 候选执行数</th><th>原版基线失败</th><th>成功与失败混合的题组</th><th>候选挽回</th><th>原成功变失败</th><th>候选额外控制步</th></tr></thead>
<tbody>
<tr><td>普通题组（沿用 3.8 普通验证批）</td><td>{cmp_o['episodes']}</td><td>{cmp_o['baseline_failures']}</td><td>{cmp_o['mixed_cells']}</td><td>{cmp_o['gained']}</td><td>{cmp_o['lost']}</td><td>{cmp_o['extra_steps']}</td></tr>
<tr class="hl"><td>按缺口定向题组</td><td>{cmp_t['episodes']}</td><td><b>{cmp_t['baseline_failures']}</b></td><td><b>{cmp_t['mixed_cells']}</b></td><td>{cmp_t['gained']}</td><td>{cmp_t['lost']}</td><td>{cmp_t['extra_steps']}</td></tr>
</tbody></table></div>
<p class="sub">两组各 160 次执行预算。普通组 0 次基线失败，无法区分候选好坏；定向组产出 11 次基线失败与 {cmp_t['mixed_cells']} 个真正有区分度的混合组，才允许打开新冻结的最终测试。注意 v1 判分曾把混合条件写死为 <code>0 &lt; current &lt; 10</code>，v2 改为按实际组大小 <code>0 &lt; current &lt; 组内实例数</code>（正式证据用 v2，混合组总数仍为 4 但成员修正）。</p>

<div class="cards-3" style="margin-top:14px">
  <div class="card"><div class="stage">独立最终批 · 完整任务成功</div><div class="big-num">{f['current']} → {f['candidate']} / {f['instances']}</div>
  <p>原版失败 {f['baseline_failures']} 次，候选全部挽回 <b>{f['gained']}</b> 次；原成功变失败（退化）<b>{f['lost']}</b> 次。逐例 <code>gained / lost / extra_steps</code> 均由配对 JSONL 重算。</p></div>
  <div class="card"><div class="stage">代价 · 控制步与执行耗时</div><div class="big-num">+{f['extra_steps']} 步</div>
  <p>控制步 {f['current_steps']:,} → {f['candidate_steps']:,}；采集器内执行耗时 {f['current_wall']} s → {f['candidate_wall']} s。多出的 124 步来自 11 条原停机轨迹继续执行剩余技能。</p></div>
  <div class="card dark" id="v39-decision"><div class="stage">版本决定（v2）</div><div class="big-num">accept_candidate_opt_in</div>
  <p><code>action = "accept_candidate_opt_in"</code>，<code>accepted = true</code>，<code>final_runs = {d['final_runs']}</code>，<code>stable = "{_esc(d['stable'])}"</code>。<b>接受为可选版本（opt-in）：候选须通过独立适配器显式加载，默认控制器不切换</b>。正式证据为 v2。</p></div>
</div>
<details class="fold"><summary>展开最终批分组明细（混合组按实际组大小判定：{_esc('、'.join(d['mixed_names']))}）</summary>
<div class="table-wrap"><table><thead><tr><th>题组</th><th>实例数</th><th>原版</th><th>候选</th><th>挽回</th><th>分组性质</th></tr></thead><tbody>{fcells}</tbody></table></div>
</details>
<p class="sub">定向组 4 个混合组（{_esc('、'.join(d['tar_mixed_names']))}）与最终批混合组成员不同，不能混写。上述 69→80 结论仅适用于这批定向风险/近边界布局，不能外推为一般机械臂任务成功率。</p>
<div class="btn-row"><button type="button" class="btn ev-btn" data-ev="rule_39">原始证据：风险规则</button>
<button type="button" class="btn ev-btn" data-ev="comparison_39">原始证据：同预算比较</button>
<button type="button" class="btn ev-btn" data-ev="release_39">原始证据：accept_candidate_opt_in</button>
<button type="button" class="btn ev-btn" data-ev="demo_9800275">原始证据：{_esc(demo['seed'])} 逐例记录</button></div>
"""


def _section_41(d: dict) -> str:
    rows_html = "".join(
        f"<tr class=\"{'hl' if r['key'] == '25.0+stop' else ''}\"><td>{_esc(r['label'])}</td><td>{r['ctrl']}</td>"
        f"<td>{r['executions']}</td><td>{r['reads0']:,}</td><td>{r['reads38']:,}</td></tr>"
        for r in d["cost_rows"]
    )
    stop_row = next(r for r in d["cost_rows"] if r["key"] == "25.0+stop")
    b = d["batches"]
    batch_html = "".join(
        f"<tr><td>{_esc(x['label'])}</td><td>{x['before']} → {x['after']} / 80</td><td>{x['gained']}（失去 {x['lost']}）</td>"
        f"<td><code>{_esc(x['selected'])}</code></td><td>{x['physical']}</td></tr>"
        for x in b
    )
    sens_html = "".join(
        f"<tr><td>{_esc(s['arm'])}</td><td><code>{_esc(s['r1_orig'])}</code></td><td><code>{_esc(s['r1_wo_open'])}</code>（n={s['r1_wo_open_n']}）</td>"
        f"<td><code>{_esc(s['r2_orig'])}</code></td><td><code>{_esc(s['r2_wo_stop'])}</code></td>"
        f"<td><code>{_esc(s['r1_no_fb'])}</code> → <code>{_esc(s['r2_no_fb'])}</code></td></tr>"
        for s in d["sensitivity"]
    )
    ce = d["counterexample"]
    ex = d["example_13600000"]
    return f"""
<div class="grid-2">
<div class="card accent">
  <div class="stage">共同验收 · 重置验证后的受控放置（同一批 {d['shared_starts']} 个起点）</div>
  <div class="big-num">94 → 109 → 120 / 120</div>
  <p>两组各自独立根据上一轮反馈选版本，第一轮都选 <code>25.0</code>，第二轮都选 <code>25.0+stop</code>，最终两个检查点对比均为 <b>打平（tie）</b>：<code>winners = ["tie", "tie"]</code>，<code>defaults_changed = false</code>。本候选同样为 <b>opt-in 可选策略</b>，不自动改默认控制。</p>
  <p class="sub"><b>口径关键</b>：94→109→120 数的是原回合之后<b>重置验证</b>中的受控放置（任务成功 + 释放前最后 10 ms 持续双指接触 + 位置误差 ≤25 mm + 未提前触桌 + 按要求释放）。原回合按任务判据成功 {d['original_success']} 次，严格受控放置只有 {d['original_controlled']} 次，原始回合另有 {d['original_reads']:,} 次回读。</p>
</div>
<div class="panel" id="v41-decision">
  <div class="stage">0 ms 与 38 ms 两个初诊视角共享同一批物理起点</div>
  <div class="big-num">共享 {d['shared_starts']} 例 · 不是 240 例</div>
  <p>存档 <code>final/cases.jsonl</code> 共 {d['rows_count']} 行，是 <code>{d['shared_starts']}</code> 个唯一起点 × 2 个初诊时刻（写入后 0 ms 与第 38 ms）。每个起点只计一次物理任务；两个视角的成绩、执行数、回读数在下方分别列出。</p>
  <p>第二轮相对上一阶段 <code>inspect_all</code>（109）：多完成 {stop_row['ctrl'] - 109} 次，少执行 <b>{abs(stop_row['exec_vs_all'])} 次</b>（{stop_row['executions']} 对 309），0 ms 少回读 <b>{abs(stop_row['reads0_vs_all']):,}</b> 次、38 ms 少回读 <b>{abs(stop_row['reads38_vs_all']):,}</b> 次。</p>
</div>
</div>
<div class="table-wrap" style="margin-top:14px"><table>
<thead><tr><th>策略（受控放置 / 120）</th><th>受控放置</th><th>执行数（含原始）</th><th>0 ms 验证回读</th><th>38 ms 验证回读</th></tr></thead>
<tbody>{rows_html}</tbody></table></div>

<div class="grid-2" style="margin-top:14px">
  <div class="panel">
    <div class="stage">一个具体例子：起点 {ex['seed']}</div>
    <p>松爪前两指关节均值 <b>{ex['mm']} mm</b>，处于新阈值 <code>{ex['cut']} mm</code> 与旧阈值 <code>{ex['base_cut']} mm</code> 之间；最后五个采样点接触指数量为 <code>{_esc(ex['contacts'])}</code>（最后一个采样点失去双指接触）。降到 {ex['cut']} mm 后触发复查并受控放置，原版分层复查则判为不受控。</p>
  </div>
  <div class="panel">
    <div class="stage">预算与独立核对</div>
    <p>最终批物理执行 {440} 次（120 原始 + 240 + 80），上限 480；训练批每批 280 次；两批合计物理分支 {d['budget']['physical']:,} 次、无扰动前缀核对 {d['budget']['prefixes']} 次。后续新独立起点排除 <code>excluded_next</code> 中的 {d['budget']['excluded_next']:,} 个起点。候选评估时共享相同仿真波次（每批上限 4 倍题数），所以表里的 <code>executions</code> 指单个策略实际分支执行数，不是总仿真预算。</p>
  </div>
</div>

<details class="fold" open><summary>两轮训练批各自选了什么（不同训练题上的挽回数不能用来比学习速度）</summary>
<div class="table-wrap"><table><thead><tr><th>训练批（各 80 题，受控放置）</th><th>受控放置变化</th><th>挽回</th><th>选中版本</th><th>共享物理执行</th></tr></thead>
<tbody>{batch_html}</tbody></table></div>
<p class="sub">第一轮定向组只改停机可挽回 {b[0]['base_stop_gain']} 次、随机组 {b[1]['base_stop_gain']} 次，均不如降到 25.0 mm。定向组选 25.0 而非 24.5 mm 时两者连成本都相同，靠预先声明的顺序决胜；随机组 25.0 mm 在每视角比 24.5 mm 少执行 10 次。两组最终选中相同改动，随机组的反馈已足够。</p>
</details>

<details class="fold"><summary>删减反馈的事后分析（sensitivity.json）：反馈确实改变选择，但不参与正式验收</summary>
<div class="table-wrap"><table><thead><tr><th>组</th><th>第 1 轮原选择</th><th>第 1 轮去掉已松爪记录</th><th>第 2 轮原选择</th><th>第 2 轮去掉停机证据</th><th>去掉全部反馈（第 1 轮 → 第 2 轮起始版）</th></tr></thead>
<tbody>{sens_html}</tbody></table></div>
<p class="sub">去掉已松爪（开度低于阈值）记录后，两组第一轮都会改为先改停机（<code>base+stop</code>）；第二轮去掉停机记录后，两组都保留 <code>25.0</code>（不再加停机取证）；去掉全部反馈时保留当轮起始版。该分析只删减可见样本重跑选择程序，未重跑另一条完整物理训练路径。</p>
</details>

<div class="btn-row" style="margin-top:10px">
  <button type="button" class="btn ev-btn" data-ev="assessment_41">原始证据：4.1 验收决定</button>
  <button type="button" class="btn ev-btn" data-ev="recount_41_final">原始证据：recount 统计</button>
  <button type="button" class="btn ev-btn" data-ev="sensitivity_41">原始证据：sensitivity.json</button>
  <button type="button" class="btn ev-btn" data-ev="example_13600000">原始证据：13600000 逐例记录</button>
</div>
"""


def _render_counterexample(d: dict) -> str:
    ce = d["counterexample"]
    return f"""
<div class="panel danger-border" id="counterexample">
  <div class="stage">反例保留 · 起点 <span class="num">{ce['seed']}</span>（两组共享的无扰动正常题，只算一个起点）</div>
  <p>在第二轮训练批（定向与随机两组共享的 clean 正常题、0 ms 与 38 ms 两个视角）中，同一起点 {ce['seed']} 在第 <b>{ce['step']}</b> 步 <code>lower</code> 阶段后因 <code>{ce['gate_reason']}</code> 拒绝 <code>{ce['intent_stage']}</code>（释放），相对漂移 <b>{ce['drift_mm']:.3f} mm</b>，开度变化 {abs(ce['ap_change_mm']):.3f} mm（很小），拒绝释放时最后五个采样点接触指数量均为 <code>{_esc(ce['contacts'])}</code>（双指仍接触）。</p>
  <p>停机后密集回读得到的回执为 <code>mismatch = false</code>——<b>没有发现目标冲突</b>，程序不执行目标纠正，保留失败（受控放置 false）。注意：这一例<b>没有独立续跑证据</b>，不能据此断定误拦，也不能说程序“本可以修复”。两个训练组与两个视角记录的是同一个起点，不能重复计数为多个失败。</p>
  <button type="button" class="btn ev-btn" data-ev="counterexample_13400126">查看 13400126 原始停机与回执记录</button>
</div>
"""


def _section_limits(d: dict) -> str:
    r, s = d["r34"], d["s352"]
    return f"""
<div class="grid-2">
  <div class="card warn">
    <div class="stage">3.4 路线经验候选 · 独立验收未过并回滚</div>
    <div class="big-num">候选 {r['candidate']} vs 最近点 {r['greedy']}（/136）</div>
    <p>留出集上：空记忆 {r['empty']}/136、中性提示 {r['neutral']}/136、路线经验候选 {r['candidate']}/136、最近点策略 <b>{r['greedy']}/136</b>。候选虽多于空记忆与中性提示，但未胜过“最近点”基线，失败原因 <code>{_esc(r['reason'])}</code>。</p>
    <p>程序按协议执行 <b>rollback（回滚）</b>，回退到 <code>{_esc(r['to_version'])}</code>（<code>global-xy-v1/empty</code>，全程几何空记忆），没有把开发集上的好看成绩直接升级。</p>
    <button type="button" class="btn ev-btn" data-ev="rollback_34">查看 3.4 回滚原始事件</button>
  </div>
  <div class="card warn">
    <div class="stage">3.5.2 中途干预 · 不是所有故障都能救回</div>
    <div class="big-num">受控放置 {s['keep_controlled']} / {s['n']}、{s['stop_controlled']} / {s['n']}、{s['close_controlled']} / {s['n']}</div>
    <p>第 66 步人为持续松爪（<code>open_66</code>，共 {s['n']} 个起点）时，原版、10 ms 监测报警后<b>停移</b>、报警后<b>重新夹紧</b>三种策略的受控放置均为 <b>0/{s['n']}</b>：物理滑落一旦发生，事后报警或停移无法把它变成受控放置。已知扰动时刻的 2 ms 预防对照为 {s['known2_controlled']}/{s['n']}，但那是预知时刻的预防对照，<b>不能算作在线恢复能力</b>。</p>
    <button type="button" class="btn ev-btn" data-ev="slip_352">查看 3.5.2 原始统计</button>
  </div>
</div>
<div class="panel" style="margin-top:14px">
  <h3>把边界一次说清：这套系统证明了什么、没有证明什么</h3>
  <ul>
    <li><b>没有语言模型，也没有模型参数训练</b>：规划与改进选择都是本地规则。所谓“自我改进”是在人划定的组件、候选、特征与判据范围内做有证据的版本选择，且会拒绝和回滚。</li>
    <li><b>任务是限定的 Fetch 桌面双检查点族</b>：3.9 的画像与出题规则针对这批训练档的四次下放误拦；4.1 只在既定阈值（25.5/25.0/24.5 mm、全查）与停机取证选项里选择。尚未证明换一批故障类型也能自主定位该改哪个部件。</li>
    <li><b>评分单位与任务分布不同</b>：3.7 是定向构造的训练基线（非自然环境成功率）；3.9 接受的是特定定向布局上的完整任务成功；4.1 考的是重置验证后的严格受控放置（原回合成功 109、受控放置 70）。三者不能拼成一条学习曲线。</li>
    <li><b>3.9 与 4.1 的候选从未一起启用并验收</b>：3.9 改的是下放阶段偏移解释（<code>axes_2mm</code>，经 <code>evolution_monitor.py</code> 适配器），4.1 改的是释放前阈值与停机后取证（<code>25.0+stop</code>），作用位置、任务分布、评分单位都不同。本页并排展示只为讲清两个改进机制，<b>不能声称二者合用也会满分</b>。</li>
    <li><b>默认控制器未自动切换，且部分改进只在可选入口</b>：3.9 为 <code>accept_candidate_opt_in</code>、4.1 为 opt-in 且 <code>defaults_changed=false</code>。旧 4.0 第一轮超预算的接受记录已作废，不进入正式证据；3.9 正式证据使用 v2 判分与决定。</li>
    <li><b>观测与复查仍在已知仿真条件下成立</b>：4.1 复查假设仿真可确定性重置复跑；仅验证了第 66 步写入扰动这一故障家族。未验证实体机械臂、传感器噪声不可复位环境、跨故障迁移或 4.1.1 低预算对照。</li>
  </ul>
</div>
"""


def build_html(data: dict, player_html: str) -> str:
    template = (HERE / "showcase.html.in").read_text(encoding="utf-8")
    js = (HERE / "showcase.js").read_text(encoding="utf-8")
    default_cell = next(c for c in data["matrix"]["cells"] if c["seed"] == data["matrix"]["default_seed"])
    payload_json = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    iframe_srcdoc = html.escape(player_html, quote=True)
    source_rows = "".join(
        f"<tr><td><code>{_esc(s['path'])}</code></td><td><code class='hash'>{s['sha256']}</code></td><td>{s['bytes']:,}</td></tr>"
        for s in data["sources"]
    )
    replacements = {
        "__TITLE__": _esc(TITLE),
        "__MATRIX__": _matrix_html(data["matrix"]),
        "__M37_SUMMARY__": (
            f"{data['matrix']['successes']}/80"
        ),
        "__M37_DETAIL_SUMMARY__": (
            f"80 个实例中两站检查点合规 {data['matrix']['checkpoint_compliant']}/80、搬运全程持物 "
            f"{data['matrix']['carried_in_air']}/80、后访约束合规 {data['matrix']['visit_last_compliant']}/32；"
            f"完整任务通过 {data['matrix']['successes']}/80，{data['matrix']['all_pass_tasks']} 道题 8/8，"
            f"4 次失败全部在下放阶段触发 <code>possible_slip</code>。"
        ),
        "__REPLAY_DEMO__": (
            f"当前内嵌存档回放首案例为起点 <b>{data['v39']['demo_case']['seed']}</b>："
            f"原版第 <b>{data['v39']['demo_case']['current_steps']}</b> 步因 <code>possible_slip</code> 停机（相对偏移 "
            f"{data['v39']['demo_case']['drift_mm']} mm），候选 <code>axes_2mm</code> 第 <b>{data['v39']['demo_case']['candidate_steps']}</b> 步完成放置，"
            f"终点误差 <b>{data['v39']['demo_case']['final_error_mm']:.2f} mm</b>（来自 3.9 最终批判分逐例记录重算核对）。"
            f"第二个案例起点 9800037 为两臂均完成的正常对照。"
        ),
        "__CASE_DETAIL__": _render_cell_detail(default_cell),
        "__SECTION_38__": _section_38(data["v38"]),
        "__SECTION_39__": _section_39(data["v39"]),
        "__SECTION_41__": _section_41(data["v41"]),
        "__COUNTEREXAMPLE__": _render_counterexample(data["v41"]),
        "__SECTION_LIMITS__": _section_limits(data["limits"]),
        "__SOURCE_ROWS__": source_rows,
        "__SOURCE_COUNT__": str(len(data["sources"])),
        "__PLAYER_SRCDOC__": iframe_srcdoc,
        "__DATA_JSON__": payload_json,
        "__SCRIPT_JS__": js,
    }
    for token, value in replacements.items():
        _require(token in template, f"template token missing: {token}")
        template = template.replace(token, value)
    _require("__SECTION_" not in template and "__MATRIX__" not in template, "unreplaced template tokens")
    _require('src="../' not in template and 'href="../' not in template, "parent-relative links are forbidden")
    return template


def _render_player_from_pair() -> tuple[str, list[int]]:
    pair = importlib.import_module("delivery.pair")
    seeds = list(pair.PAIR_SEEDS)
    _require(len(seeds) > 0, "delivery.pair.PAIR_SEEDS is empty")
    payload = pair.build_payload(mode="archive", seeds=seeds)
    player_html = pair.render_player(payload)
    _require(isinstance(player_html, str) and len(player_html) > 200
             and ("<html" in player_html.lower() or "<!doctype" in player_html.lower()),
             "pair.render_player must return a complete self-contained HTML document")
    _require("<script src=" not in player_html.lower(), "embedded player must not load external scripts")
    return player_html, seeds


def generate(out, evidence_root: Path | str | None = None) -> Path:
    """Validate and recompute all evidence, then write index.html and manifest.json into a new directory."""
    out_path = Path(out)
    if out_path.exists():
        raise FileExistsError(f"output directory already exists (refusing to overwrite): {out_path}")

    data = build_data(evidence_root=evidence_root)
    player_html, player_seeds = _render_player_from_pair()
    page_html = build_html(data, player_html)
    html_bytes = page_html.encode("utf-8")
    html_sha = _sha(html_bytes)

    manifest = {
        "schema": "robot-arm-harness-showcase-v1",
        "title": TITLE,
        "html": "index.html",
        "html_sha256": html_sha,
        "sources": data["sources"],
        "data_summary": data["data_summary"],
        "player": {
            "source": "delivery.pair",
            "mode": "archive",
            "seeds": player_seeds,
            "embed": "iframe srcdoc",
            "player_html_sha256": _sha(player_html.encode("utf-8")),
        },
        "counts": {"source_files": len(data["sources"]), "html_bytes": len(html_bytes)},
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    out_path.mkdir(parents=False, exist_ok=False)
    (out_path / "index.html").write_bytes(html_bytes)
    (out_path / "manifest.json").write_bytes(manifest_bytes)
    return out_path


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Generate the self-contained offline showcase page.")
    parser.add_argument("out", help="New output directory (must not exist)")
    args = parser.parse_args(argv)
    path = generate(args.out)
    print(f"wrote {path / 'index.html'} and {path / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
