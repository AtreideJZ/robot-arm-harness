"""Delivery v1.0 dual-lane pair player tests: evidence integrity, contract, replay and live parity."""
import base64
import copy
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from delivery import pair
from evolution_grade import run_metrics
from evolution_monitor import physical

CORE_FIELDS = ("result", "trace", "actions", "decisions", "checks")
_ARCHIVE_CACHE = None


def archive_payload():
    global _ARCHIVE_CACHE
    if _ARCHIVE_CACHE is None:
        _ARCHIVE_CACHE = pair.build_payload("archive")
    return _ARCHIVE_CACHE


def case_for(payload, seed):
    return next(c for c in payload["cases"] if c["seed"] == seed)


def json_norm(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True))


class TestPairContractAndPlayer(unittest.TestCase):
    def test_constants_and_invalid_arguments(self):
        self.assertEqual(pair.PAIR_SEEDS, (9800275, 9800037))
        self.assertIsInstance(pair.PAIR_SEEDS, tuple)
        for bad_mode in ("replay", "ARCHIVE", "", None, 1):
            with self.subTest(mode=bad_mode), self.assertRaises(ValueError):
                pair.build_payload(mode=bad_mode)
        for bad_seeds in ((), (True,), ("9800275",), (9800037, 9800037), 9800275):
            with self.subTest(seeds=bad_seeds), self.assertRaises(ValueError):
                pair.build_payload(mode="archive", seeds=bad_seeds)
        with self.assertRaises(ValueError):
            pair.build_payload(mode="archive", seeds=(424242,))

    def test_payload_contract_and_background_facts(self):
        payload = archive_payload()
        for key in ("schema", "provenance", "cases", "frames"):
            self.assertIn(key, payload)
        self.assertEqual(json.loads(json.dumps(payload, allow_nan=False)), payload)
        prov = payload["provenance"]
        self.assertEqual(prov["mode"], "archive")
        self.assertEqual(prov["source_label"], "存档回放")
        self.assertEqual(prov["control_default"], "unchanged")
        self.assertEqual(prov["candidate_config"], {"kind": "axes", "aperture_m": 0.002})
        self.assertEqual([c["seed"] for c in payload["cases"]], list(pair.PAIR_SEEDS))

        main = case_for(payload, 9800275)
        self.assertFalse(main["current"]["result"]["success"])
        self.assertEqual(main["current"]["end_step"], 64)
        self.assertEqual(main["current"]["result"]["end_reason"], "gate_blocked")
        self.assertEqual(main["current"]["executed_actions"], 64)
        self.assertTrue(main["candidate"]["result"]["success"])
        self.assertEqual(main["candidate"]["end_step"], 75)
        self.assertEqual(round(main["candidate"]["result"]["final_error_m"] * 1000, 3), 11.522)
        self.assertEqual(main["current"]["result"]["max_steps"], 80)

        ctrl = case_for(payload, 9800037)
        self.assertTrue(ctrl["current"]["result"]["success"])
        self.assertTrue(ctrl["candidate"]["result"]["success"])
        self.assertEqual((ctrl["current"]["end_step"], ctrl["candidate"]["end_step"]), (75, 75))

        for side in ("current", "candidate"):
            run_rows = main[side]["rows"]
            self.assertEqual(len(run_rows), len(main[side]["trace"]))
            for i, r in enumerate(run_rows):
                self.assertEqual(r["step"], i)
                self.assertTrue(0 <= r["frame"] < len(payload["frames"]))
        for b64 in payload["frames"]:
            raw = base64.b64decode(b64)
            self.assertEqual(raw[:4], b"RIFF")
            self.assertEqual(raw[8:12], b"WEBP")

    def test_divergence_freeze_and_component_thresholds(self):
        payload = archive_payload()
        main = case_for(payload, 9800275)
        self.assertTrue(main["diverges"])
        self.assertEqual(main["fork_observation_step"], 64)
        self.assertEqual(main["rejected_action_step"], 65)
        self.assertEqual(main["rejected_stage"], "lower")
        self.assertEqual(main["shared_observation_count"], 65)
        self.assertEqual(main["shared_action_count"], 64)
        self.assertEqual(main["last_shared_observation_step"], 64)
        self.assertFalse(main["fork_detail"]["current_gate_allow"])
        self.assertTrue(main["fork_detail"]["candidate_gate_allow"])
        self.assertEqual(main["fork_detail"]["observation_step"], 64)
        self.assertEqual(main["fork_detail"]["action_step"], 65)

        cur_frames = [r["frame"] for r in main["current"]["rows"]]
        cand_frames = [r["frame"] for r in main["candidate"]["rows"]]
        self.assertEqual(cur_frames[:65], cand_frames[:65])

        obs64, frame64, frozen64 = pair.lane_frame_state(main["current"], 64)
        self.assertEqual((obs64, frozen64), (64, False))
        for t in range(65, 76):
            o, f, frozen = pair.lane_frame_state(main["current"], t)
            self.assertEqual((o, f, frozen), (64, frame64, True))
            co, cf, cfr = pair.lane_frame_state(main["candidate"], t)
            self.assertEqual(co, t)
            self.assertFalse(cfr)
            if t == 65:
                self.assertNotEqual(cf, f)

        th = payload["thresholds"]
        self.assertEqual(th["candidate"], {"xy_m": .012, "z_m": .004, "opening_m": .002, "total_m": None})
        self.assertEqual(th["current"]["drift_warning_m"], .01)
        d_cur = main["current"]["rows"][64]["deltas"]
        d_cand = main["candidate"]["rows"][64]["deltas"]
        self.assertEqual(d_cur, d_cand)
        self.assertLess(d_cur["xy"], .012)
        self.assertLess(abs(d_cur["z"]), .004)
        self.assertLess(abs(d_cur["opening"]), .002)
        self.assertGreaterEqual(d_cur["total"], th["current"]["drift_warning_m"])
        self.assertIsNone(main["candidate"]["rows"][64]["candidate_warning"])
        self.assertEqual(main["current"]["checks"][64]["monitor"]["reason"], "possible_slip")
        self.assertEqual(main["current"]["checks"][64]["gate"]["allow"], False)
        self.assertEqual(main["candidate"]["checks"][64]["gate"]["allow"], True)
        self.assertEqual(main["candidate"]["checks"][64]["executed_step"], 65)
        self.assertEqual(main["current"]["decisions"][-1]["rejected_step"], 65)

        ctrl = case_for(payload, 9800037)
        self.assertFalse(ctrl["diverges"])
        self.assertIsNone(ctrl["fork_observation_step"])
        o, _, frozen = pair.lane_frame_state(ctrl["current"], 65)
        self.assertEqual((o, frozen), (65, False))

    def test_render_player_standalone_and_safe_escaping(self):
        payload = archive_payload()
        html = pair.render_player(payload)
        self.assertIsInstance(html, str)
        self.assertTrue(html.lstrip().lower().startswith("<!doctype html>"))
        low = html.lower()
        for forbidden in ('src="http', "src='http", 'href="http', "href='http", "url(http", "@import", "<script src="):
            self.assertNotIn(forbidden, low)
        tag = '<script type="application/json" id="pairPayload">'
        start = html.index(tag) + len(tag)
        end = html.index("</script>", start)
        segment = html[start:end]
        self.assertNotIn("<", segment)
        self.assertEqual(json.loads(segment), payload)

        evil = copy.deepcopy(payload)
        marker = "</script><script>window.pwned=1</script><b>x</b>"
        evil["provenance"]["sample_note"] = marker
        evil_html = pair.render_player(evil)
        self.assertNotIn(marker, evil_html)
        s2 = evil_html.index(tag) + len(tag)
        e2 = evil_html.index("</script>", s2)
        self.assertNotIn("<", evil_html[s2:e2])
        self.assertEqual(json.loads(evil_html[s2:e2])["provenance"]["sample_note"], marker)

        bad_nan = copy.deepcopy(payload)
        bad_nan["provenance"]["nan_test"] = float("nan")
        with self.assertRaises(ValueError):
            pair.render_player(bad_nan)
        with self.assertRaises(ValueError):
            pair.render_player({"schema": pair.SCHEMA})

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_player_script_syntax(self):
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "pair_player.js"
            shutil.copy2(pair.SCRIPT, js)
            subprocess.run([shutil.which("node"), "--check", str(js)], check=True,
                           capture_output=True, text=True)


class TestPairEvidenceRejection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.counter = 0

    def _copy(self, key):
        self.counter += 1
        src = pair.SOURCES[key]
        dst = self.tmp / f"{self.counter}_{Path(src).name}"
        shutil.copy2(src, dst)
        return dst

    def test_each_single_source_tamper_rejected(self):
        json_fields = {
            "manifest": ("candidate_sha256", "0" * 64),
            "runs_receipt": ("raw_sha256", "0" * 64),
            "grade_verification": ("cases_sha256", "0" * 64),
            "design_receipt": ("design_sha256", "0" * 64),
        }
        for key in pair.SOURCES:
            with self.subTest(source=key):
                bad = self._copy(key)
                if key in json_fields:
                    field, value = json_fields[key]
                    obj = json.loads(bad.read_text(encoding="utf-8"))
                    obj[field] = value
                    bad.write_text(json.dumps(obj), encoding="utf-8")
                else:
                    bad.write_bytes(bad.read_bytes() + b"\n")
                with patch.dict(pair.SOURCES, {key: bad}):
                    with self.assertRaises(ValueError):
                        pair.build_payload("archive", seeds=(9800275,))

    def test_missing_evidence_files_and_lines_rejected_even_with_updated_hashes(self):
        with patch.dict(pair.SOURCES, {"cases": self.tmp / "does-not-exist.jsonl"}):
            with self.assertRaises(ValueError):
                pair.build_payload("archive", seeds=(9800275,))

        cases_src = pair.SOURCES["cases"]
        lines = cases_src.read_text(encoding="utf-8").splitlines()
        for label, kept in (("drop_middle", lines[:7] + lines[8:]), ("drop_last", lines[:-1])):
            with self.subTest(label=label):
                bad_cases = self.tmp / f"{label}_cases.jsonl"
                bad_cases.write_text("\n".join(kept) + "\n", encoding="utf-8")
                gv = json.loads(pair.SOURCES["grade_verification"].read_text(encoding="utf-8"))
                gv["cases_sha256"] = sha256(bad_cases.read_bytes()).hexdigest()
                bad_gv = self.tmp / f"{label}_gv.json"
                bad_gv.write_text(json.dumps(gv), encoding="utf-8")
                with patch.dict(pair.SOURCES, {"cases": bad_cases, "grade_verification": bad_gv}):
                    with self.assertRaises(ValueError):
                        pair.build_payload("archive", seeds=(9800275,) if label == "drop_middle" else pair.PAIR_SEEDS)

    def test_hash_consistent_forged_gate_record_rejected_by_physical_replay(self):
        raw_lines = []
        with gzip.open(pair.SOURCES["raw"], "rt", encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                if row["layout"]["seed"] == 9800275:
                    row["runs"]["current"]["checks"][-1]["gate"]["allow"] = True
                raw_lines.append(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
        bad_raw = self.tmp / "forged_raw.jsonl.gz"
        bad_raw.write_bytes(gzip.compress(("\n".join(raw_lines) + "\n").encode("utf-8")))
        new_raw_sha = sha256(bad_raw.read_bytes()).hexdigest()

        receipt = json.loads(pair.SOURCES["runs_receipt"].read_text(encoding="utf-8"))
        receipt["raw_sha256"] = new_raw_sha
        bad_receipt = self.tmp / "forged_receipt.json"
        bad_receipt.write_text(json.dumps(receipt), encoding="utf-8")

        gv = json.loads(pair.SOURCES["grade_verification"].read_text(encoding="utf-8"))
        gv["source"]["raw_sha256"] = new_raw_sha
        bad_gv = self.tmp / "forged_gv.json"
        bad_gv.write_text(json.dumps(gv), encoding="utf-8")

        with patch.dict(pair.SOURCES, {"raw": bad_raw, "runs_receipt": bad_receipt,
                                       "grade_verification": bad_gv}):
            with self.assertRaises(ValueError):
                pair.build_payload("archive", seeds=(9800275,))

    def test_corrupt_run_structure_and_action_rejected(self):
        design = json.loads(pair.SOURCES["design"].read_text(encoding="utf-8"))
        layout = next(l for l in design["layouts"] if l["seed"] == 9800275)
        with gzip.open(pair.SOURCES["raw"], "rt", encoding="utf-8") as handle:
            row = next(r for r in (json.loads(line) for line in handle)
                       if r["layout"]["seed"] == 9800275)
        base_run = row["runs"]["current"]
        pair._verify_run(layout, copy.deepcopy(base_run), None)

        truncated = copy.deepcopy(base_run)
        truncated["trace"] = truncated["trace"][:-1]
        with self.assertRaises(ValueError):
            pair._verify_run(layout, truncated, None)

        changed_action = copy.deepcopy(base_run)
        changed_action["actions"][10]["applied_action"] = [0, 0, 0, 1]
        with self.assertRaises(ValueError):
            pair._verify_run(layout, changed_action, None)


class TestPairGenerateAndLive(unittest.TestCase):
    def test_archive_generate_overwrite_refusal_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            occupied = tmp_path / "occupied"
            occupied.mkdir()
            with self.assertRaises(FileExistsError):
                pair.generate(occupied, mode="archive", seeds=(9800037,))
            self.assertEqual(list(occupied.iterdir()), [])

            as_file = tmp_path / "plain_file"
            as_file.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                pair.generate(as_file, mode="archive", seeds=(9800037,))

            out = tmp_path / "archive_out"
            report = pair.generate(out, mode="archive", seeds=(9800037,))
            self.assertEqual(report["mode"], "archive")
            self.assertTrue((out / "replay.html").is_file())
            self.assertTrue((out / "verification.json").is_file())
            self.assertFalse((out / "runs.json").exists())
            self.assertEqual(json.loads((out / "verification.json").read_text(encoding="utf-8")), report)
            self.assertEqual(sha256((out / "replay.html").read_bytes()).hexdigest(), report["html_sha256"])
            before = (out / "replay.html").read_bytes()
            with self.assertRaises(FileExistsError):
                pair.generate(out, mode="archive", seeds=(9800037,))
            self.assertEqual((out / "replay.html").read_bytes(), before)

    def test_live_generate_and_core_consistency_with_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "live_out"
            report = pair.generate(out, mode="live", seeds=(9800275,))
            self.assertEqual(report["mode"], "live")
            for name in ("replay.html", "verification.json", "runs.json"):
                self.assertTrue((out / name).is_file(), name)
            report_disk = json.loads((out / "verification.json").read_text(encoding="utf-8"))
            self.assertEqual(report_disk["runs_sha256"],
                             sha256((out / "runs.json").read_bytes()).hexdigest())

            runs_doc = json.loads((out / "runs.json").read_text(encoding="utf-8"))
            self.assertEqual(runs_doc["schema"], pair.LIVE_RUNS_SCHEMA)
            self.assertEqual(len(runs_doc["pairs"]), 1)
            pair_rec = runs_doc["pairs"][0]
            layout = pair_rec["layout"]
            self.assertEqual(layout["seed"], 9800275)
            cfg = runs_doc["candidate_config"]
            archived_case = case_for(archive_payload(), 9800275)

            for side, arm_cfg in (("current", None), ("candidate", cfg)):
                run = pair_rec["runs"][side]
                self.assertIsInstance(run["wall_seconds"], (int, float))
                self.assertTrue(run["planning"])
                self.assertIn("request_id", run["planning"][0]["context"])
                self.assertIn("elapsed_ms", run["planning"][0])
                physical(layout, run, arm_cfg)
                metrics = run_metrics(layout, run, arm_cfg)
                self.assertEqual({k: v for k, v in metrics.items() if k != "wall_seconds"},
                                 {k: v for k, v in pair_rec["metrics"][side].items() if k != "wall_seconds"})
                for field in CORE_FIELDS:
                    self.assertEqual(json_norm(run[field]), json_norm(archived_case[side][field]),
                                     f"{side}.{field} differs between live and archive")
            self.assertEqual(report["live_vs_archive"],
                             [{"seed": 9800275, "current_core_equal": True, "candidate_core_equal": True}])
            self.assertIn("现场重跑", (out / "replay.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
