"""Unit tests for v1 CLI routing, output guards and pure reproduction comparators."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

import delivery
from delivery import cli
from delivery.reproduce import (
    EXPECTED_39_FINAL, check_39_release_compatible, check_39_totals, compare_case_outcomes,
    diff_leaves, partition_diffs, project_cwd, require_file, strip_volatile,
    validate_new_output, verify_41_outcome, feedback_costs,
)

ROOT = Path(__file__).resolve().parent


def _case(seed, current=True, candidate=True, end_reason="plan_complete"):
    return dict(
        layout={"seed": seed},
        current={"success": current, "end_reason": "plan_complete" if current else end_reason,
                 "wall_seconds": 1.5},
        candidate={"success": candidate, "end_reason": "plan_complete",
                   "wall_seconds": 1.7},
        gained=(not current and candidate), lost=(current and not candidate),
        extra_steps=1 if (not current and candidate) else 0,
    )


class OutputProtectionTests(unittest.TestCase):
    def test_new_output_and_protected_locations(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            existing = base / "already"
            existing.mkdir()
            marker = existing / "keep.txt"
            marker.write_text("untouched", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                validate_new_output(existing, ROOT)
            with self.assertRaises(FileExistsError):
                validate_new_output(ROOT, ROOT)
            with self.assertRaises(ValueError):
                validate_new_output(ROOT / "results" / "brand-new", ROOT)
            fresh = validate_new_output(base / "nested" / "new", ROOT)
            self.assertFalse(fresh.exists())
            self.assertEqual(marker.read_text(encoding="utf-8"), "untouched")

    def test_cli_refuses_existing_out_without_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "out"
            existing.mkdir()
            (existing / "sentinel.txt").write_text("keep", encoding="utf-8")
            with mock.patch.object(cli, "run_audit") as audit_mock:
                code = cli.main(["audit", "--out", str(existing)])
            self.assertEqual(code, 1)
            audit_mock.assert_not_called()
            self.assertEqual((existing / "sentinel.txt").read_text(encoding="utf-8"), "keep")


class CLIRoutingTests(unittest.TestCase):
    def test_demo_modes_and_seeds_and_showcase(self):
        calls = {}

        def fake_pair_generate(out, mode, seeds):
            calls["pair"] = (Path(out), mode, tuple(seeds))
            Path(out).mkdir(parents=True, exist_ok=False)
            (Path(out) / "replay.html").write_text("<html>ok</html>", encoding="utf-8")

        def fake_showcase_generate(out):
            calls["showcase"] = Path(out)
            Path(out).mkdir(parents=True, exist_ok=False)
            (Path(out) / "index.html").write_text("<html>s</html>", encoding="utf-8")
            (Path(out) / "manifest.json").write_text("{}", encoding="utf-8")

        fake_pair = types.SimpleNamespace(PAIR_SEEDS=(9800275, 9800037), generate=fake_pair_generate)
        fake_showcase = types.SimpleNamespace(generate=fake_showcase_generate)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(sys.modules, {"delivery.pair": fake_pair, "delivery.showcase": fake_showcase}), \
                mock.patch.object(delivery, "pair", fake_pair, create=True), \
                mock.patch.object(delivery, "showcase", fake_showcase, create=True):
            base = Path(tmp)
            self.assertEqual(cli.main(["demo", "--out", str(base / "live")]), 0)
            self.assertEqual(calls["pair"][1:], ("live", (9800275, 9800037)))
            self.assertEqual(cli.main(["demo", "--archive", "--out", str(base / "arch")]), 0)
            self.assertEqual(calls["pair"][1], "archive")
            self.assertEqual(cli.main(["demo", "--live", "--out", str(base / "exp")]), 0)
            self.assertEqual(calls["pair"][1], "live")
            self.assertEqual(cli.main(["showcase", "--out", str(base / "show")]), 0)
            self.assertEqual(calls["showcase"], (base / "show").resolve())
            with self.assertRaises(SystemExit):
                cli.main(["demo", "--live", "--archive", "--out", str(base / "bad")])

    def test_heavy_commands_route_to_functions(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with mock.patch.object(cli, "run_audit", return_value={"passed": True}) as a, \
                    mock.patch.object(cli, "run_reproduce", return_value={"passed": True}) as r, \
                    mock.patch("delivery.pack.build_packages", return_value={
                        "full": {"path": str(base / "f")}, "demo": {"path": str(base / "d")}
                    }) as p:
                self.assertEqual(cli.main(["audit", "--out", str(base / "a")]), 0)
                self.assertEqual(Path(a.call_args.args[1]), (base / "a").resolve())
                self.assertEqual(cli.main(["reproduce", "--out", str(base / "r")]), 0)
                self.assertEqual(Path(r.call_args.args[1]), (base / "r").resolve())
                self.assertEqual(cli.main(["package", "--out", str(base / "p")]), 0)
                self.assertEqual(Path(p.call_args.args[0]), (base / "p").resolve())

    def test_project_cwd_restores_and_relative_out_uses_caller_cwd(self):
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp).resolve()
            with self.assertRaises(RuntimeError):
                with project_cwd(target):
                    self.assertEqual(Path.cwd(), target)
                    raise RuntimeError("boom")
            self.assertEqual(Path.cwd(), original)
        with tempfile.TemporaryDirectory() as tmp:
            caller = Path(tmp).resolve()
            old = Path.cwd()
            try:
                import os
                os.chdir(caller)
                with mock.patch.object(cli, "run_audit", return_value={"passed": True}) as a:
                    self.assertEqual(cli.main(["audit", "--out", "relative-audit"]), 0)
                self.assertEqual(Path(a.call_args.args[1]), (caller / "relative-audit").resolve())
            finally:
                os.chdir(old)

    def test_v1_entrypoint_from_foreign_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            help_run = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ROOT / "v1.py"), "--help"],
                cwd=cwd, capture_output=True, text=True, timeout=60)
            self.assertEqual(help_run.returncode, 0, help_run.stderr)
            for word in ("demo", "showcase", "audit", "reproduce", "package"):
                self.assertIn(word, help_run.stdout)
            (cwd / "taken").mkdir()
            fail_run = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ROOT / "v1.py"), "audit",
                 "--out", "taken"], cwd=cwd, capture_output=True, text=True, timeout=60)
            self.assertEqual(fail_run.returncode, 1)
            self.assertIn("already exists", fail_run.stderr.lower())
            self.assertFalse((cwd / "audit").exists())


class PureComparatorTests(unittest.TestCase):
    def test_39_totals_and_release_compatibility(self):
        check_39_totals(dict(EXPECTED_39_FINAL, current_steps=5876, wall_seconds=99))
        with self.assertRaises(ValueError):
            check_39_totals(dict(EXPECTED_39_FINAL, gained=10))
        check_39_totals(dict(current=3, candidate=4, gained=1, lost=0, instances=4, extra_steps=2),
                        expected=dict(current=3, candidate=4, gained=1, lost=0, instances=4, extra_steps=2))
        with self.assertRaises(ValueError):
            check_39_totals(dict(instances=1), expected=dict(current=1, gained=1, lost=0, instances=1))

        archive = ROOT / "results"
        release = json.loads((archive / "phase3-9-release-v2/assessment.json").read_text(encoding="utf-8"))
        info = check_39_release_compatible(release)
        self.assertEqual(info["action"], "accept_candidate_opt_in")
        bad = deepcopy(release)
        bad["final"]["lost"] = 1
        with self.assertRaises(ValueError):
            check_39_release_compatible(bad)
        bad2 = deepcopy(release)
        bad2["action"] = "keep_original"
        bad2["accepted"] = False
        with self.assertRaises(ValueError):
            check_39_release_compatible(bad2)

    def test_per_case_outcomes_ignore_volatile_fields(self):
        old = [_case(11, False, True, "gate_blocked"), _case(12, True, True)]
        fresh = deepcopy(old)
        fresh[0]["current"]["wall_seconds"] = 999.9
        fresh[0]["candidate"]["request_id"] = "req-123"
        fresh[0]["created"] = "2027-01-01T00:00:00Z"
        self.assertEqual(compare_case_outcomes(fresh, old), [])
        stripped = strip_volatile(fresh[0])
        self.assertNotIn("created", stripped)
        self.assertNotIn("wall_seconds", stripped["current"])
        self.assertNotIn("request_id", stripped["candidate"])
        changed = deepcopy(old)
        changed[1]["candidate"]["success"] = False
        changed[1]["lost"] = True
        self.assertEqual(len(compare_case_outcomes(changed, old)), 1)

    def test_diff_partition_whitelists_only_volatile_and_hash_fields(self):
        fresh = dict(total=dict(current=69, gained=11, wall_seconds=22.0),
                     cases_sha256="abc", created="now", extra=1)
        archive = dict(total=dict(current=69, gained=11, wall_seconds=18.0),
                       cases_sha256="def", created="then", extra=2)
        allowed, unexpected = partition_diffs(
            diff_leaves(fresh, archive),
            lambda p: p.rsplit(".", 1)[-1] in {"wall_seconds", "cases_sha256", "created"})
        self.assertEqual(len(allowed), 3)
        self.assertEqual(unexpected, [("extra", 1, 2)])

    def test_41_archive_outcome_and_mutations(self):
        archive = ROOT / "results/phase4-1"
        assessment = json.loads((archive / "assessment.json").read_text(encoding="utf-8"))
        versions = json.loads((archive / "versions.json").read_text(encoding="utf-8"))
        info = verify_41_outcome(assessment, versions)
        self.assertEqual(info["controlled_progression"]["targeted"]["0"], [94, 109, 120])
        self.assertEqual(info["winners"], ["tie", "tie"])
        costs = feedback_costs(archive)
        self.assertEqual(costs["total_physical"], 1560)
        for mutate in (
            lambda d: d.update(winners=["targeted", "tie"]),
            lambda d: d["arms"]["random"]["measures"]["r1"]["0"].update(controlled=110),
            lambda d: d.update(defaults_changed=True),
        ):
            bad = deepcopy(assessment)
            mutate(bad)
            with self.assertRaises(ValueError):
                verify_41_outcome(bad, versions)
        bad_v = deepcopy(versions)
        bad_v["paths"]["targeted"] = ["base", "base"]
        with self.assertRaises(ValueError):
            verify_41_outcome(assessment, bad_v)

    def test_missing_evidence_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                require_file(Path(tmp) / "absent.json")


if __name__ == "__main__":
    unittest.main()
