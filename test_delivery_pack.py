"""Whitelist, isolation and hygiene tests for the v1.0 open-source packages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from delivery.pack import (
    FULL_TESTS, build_packages, collect_full_sources, find_broken_links,
    find_private_paths, find_sensitive_files, results_whitelist_paths,
    verify_package_metadata,
)

ROOT = Path(__file__).resolve().parent
FIXTURE_HTML = b"<!doctype html><html><head><meta charset='utf-8'><title>Harness v1.0</title></head><body><h1>fixture showcase</h1></body></html>\n"

GUARD = '''import os, sys
_forbidden = os.path.normcase(os.path.abspath(os.environ["ROBOT_ARM_FORBIDDEN_ROOT"]))
_venv = os.path.normcase(os.path.abspath(os.path.join(_forbidden, ".venv")))
def _hook(event, args):
    if event not in {"open", "io.open", "os.open", "os.listdir", "os.scandir", "os.stat"}:
        return
    if not args or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    path = os.path.normcase(os.path.abspath(os.fsdecode(args[0])))
    if path == _venv or path.startswith(_venv + os.sep):
        return
    if path == _forbidden or path.startswith(_forbidden + os.sep):
        raise PermissionError("Forbidden original-workspace access: " + os.fsdecode(args[0]))
sys.addaudithook(_hook)
'''

ISOLATED_CHECK = r'''
import json
from pathlib import Path
import unittest
import feedback_run
import capability_baseline
import evolution_suite
import generation_suite

spec = feedback_run.manifest()
assert len(spec["excluded_next"]) == 2536
assert len(capability_baseline.frozen(Path("results/phase3-7-design"))) == 80
candidate = Path("results/phase3-8-candidate/candidate.json")
assert len(evolution_suite.frozen(Path("results/phase3-8-validation-design"), candidate)) == 80
assert len(evolution_suite.frozen(Path("results/phase3-8-test-design"), candidate)) == 80
rule = Path("results/phase3-9-targeted-design/rule.json")
assert len(generation_suite.frozen(Path("results/phase3-9-targeted-design"), rule, candidate)) == 80
assert len(generation_suite.frozen(Path("results/phase3-9-final-design"), rule, candidate)) == 80
names = [
    "test_capability", "test_evolution", "test_generation",
    "test_feedback", "test_lower", "test_delivery_reproduce",
]
suite = unittest.defaultTestLoader.loadTestsFromNames(names)
result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
'''


class PackagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_base = Path(tempfile.mkdtemp(dir=ROOT.parent, prefix="v1-pkg-test-")).resolve()
        assert not cls.temp_base.is_relative_to(ROOT.resolve())
        cls.out_dir = cls.temp_base / "out"
        cls.summary = build_packages(cls.out_dir, root=ROOT, showcase_html=FIXTURE_HTML)
        cls.full = cls.out_dir / "robot-arm-harness-v1.0"
        cls.demo = cls.out_dir / "robot-arm-harness-v1.0-demo"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp_base, ignore_errors=True)

    def test_whitelist_exact_coverage_and_origins(self):
        sources = collect_full_sources(ROOT)
        root_resolved = ROOT.resolve()
        for rel, source in sources.items():
            self.assertTrue(source.is_file(), rel)
            self.assertTrue(source.resolve().is_relative_to(root_resolved), (rel, source))
            self.assertNotIn("results/../", rel)

        root_non_test_py = {p.name for p in ROOT.glob("*.py") if not p.name.startswith("test_")}
        self.assertTrue(root_non_test_py.issubset(set(sources)))
        for name in FULL_TESTS:
            self.assertIn(name, sources)
            self.assertTrue((self.full / name).is_file())

        required_results = [
            "results/phase3-6-6-check/design.json",
            "results/phase3-6-6-check/cases.jsonl",
            "results/phase3-6-6-check/wave0.jsonl.gz",
            "results/phase3-2-3-runs/raw.jsonl.gz",
            "results/phase3-2-3-runs/receipt.json",
            "results/phase3-5-runs/raw.jsonl.gz",
            "results/phase3-5-1-runs/raw.jsonl.gz",
            "results/phase3-8-test-design/design.json",
            "results/phase3-8-validation-design/candidate.json",
            "results/phase4-0-train-v10/cases.jsonl",
            "results/phase4-0-1-v2/final/design.json",
            "results/phase3-9-final-runs/raw.jsonl.gz",
            "results/phase3-9-final-runs/manifest.json",
            "results/phase3-9-final-runs/receipt.json",
            "results/phase3-9-final-design/design.json",
            "results/phase3-9-comparison-v2/comparison.json",
            "results/phase3-9-release-v2/assessment.json",
        ]
        for batch in ("r1-targeted", "r1-random", "r2-targeted", "r2-random", "final"):
            for name in ("wave0.jsonl.gz", "wave1.jsonl.gz", "wave2.jsonl.gz", "cases.jsonl", "verification.json", "audit.json"):
                required_results.append(f"results/phase4-1/{batch}/{name}")
        listed = set(results_whitelist_paths())
        for rel in required_results:
            self.assertIn(rel, listed)
            self.assertIn(rel, sources)

        import delivery.showcase as showcase_mod
        for rel in showcase_mod.SOURCE_PATHS:
            self.assertIn(rel, listed, f"showcase dependency not whitelisted: {rel}")
        for name in ("pair_player.html.in", "pair_player.js", "showcase.html.in", "showcase.js"):
            if (ROOT / "delivery" / name).is_file():
                self.assertIn(f"delivery/{name}", sources)

    def test_layout_docs_tests_metadata_and_checksums(self):
        self.assertEqual((self.full / "pyproject.toml").read_bytes(), (ROOT / "pyproject.toml").read_bytes())
        self.assertEqual((self.full / "uv.lock").read_bytes(), (ROOT / "uv.lock").read_bytes())
        self.assertEqual((self.full / "arm.py").read_bytes(), (ROOT / "arm.py").read_bytes())
        self.assertEqual((self.full / "README.md").read_bytes(), (ROOT / "delivery/docs/README.md").read_bytes())
        self.assertEqual((self.full / "docs/README.md").read_bytes(), (ROOT / "delivery/docs/README.md").read_bytes())
        self.assertTrue((self.full / "docs/QUICKSTART.md").is_file())
        self.assertTrue((self.full / "delivery/pair.py").is_file())
        self.assertTrue((self.full / "delivery/showcase.py").is_file())
        self.assertIn("AtreideJZ", (self.full / "LICENSE").read_text(encoding="utf-8"))
        self.assertEqual((self.full / "index.html").read_bytes(), FIXTURE_HTML)
        self.assertFalse((self.full / "test_arm.py").exists())
        self.assertTrue((self.full / "test_lower.py").is_file())
        self.assertFalse((self.full / "docs/harness.html").exists())

        full_manifest = verify_package_metadata(self.full)
        demo_manifest = verify_package_metadata(self.demo)
        self.assertGreater(full_manifest["file_count"], 200)
        self.assertEqual(full_manifest["extra"]["tests"], list(FULL_TESTS))
        for manifest in (full_manifest, demo_manifest):
            for source in manifest["file_sources"].values():
                self.assertFalse(source.startswith("/") or (len(source) > 1 and source[1] == ":"), source)
        self.assertTrue((self.demo / "index.html").is_file())
        self.assertTrue((self.demo / "LICENSE").is_file())
        self.assertTrue((self.demo / "README.md").is_file() or (self.demo / "QUICKSTART.md").is_file())

    def test_missing_whitelist_fails_before_creating_output(self):
        fake_root = self.temp_base / "fake-root"
        fake_root.mkdir(exist_ok=True)
        target_out = self.temp_base / "should-not-exist"
        with self.assertRaises(FileNotFoundError) as ctx:
            build_packages(target_out, root=fake_root, showcase_html=FIXTURE_HTML)
        self.assertIn("results/", str(ctx.exception))
        self.assertFalse(target_out.exists())

    def test_sensitive_private_paths_and_broken_links(self):
        for package in (self.full, self.demo):
            rels = [p.relative_to(package).as_posix() for p in package.rglob("*") if p.is_file()]
            self.assertEqual(find_sensitive_files(rels), [])
            texts = {}
            for p in package.rglob("*"):
                if not p.is_file() or p.suffix == ".gz":
                    continue
                if p.suffix in (".py", ".md", ".json", ".jsonl", ".toml", ".txt", ".html", ".in", ".js") or p.name in ("LICENSE",):
                    texts[p.relative_to(package).as_posix()] = p.read_text(encoding="utf-8", errors="ignore")
            self.assertEqual(find_private_paths(texts), [])
            self.assertEqual(find_broken_links(package), [])

        # Negative control proves the scanners actually fire.
        bad_dir = self.temp_base / "bad-scanner-fixture"
        bad_dir.mkdir()
        (bad_dir / ".env").write_text("TOKEN=x", encoding="utf-8")
        (bad_dir / "note.md").write_text("[broken](missing-target.md)\n", encoding="utf-8")
        (bad_dir / "path.txt").write_text("C" + ":/Us" + "ers/example" + "/x\n", encoding="utf-8")
        rels = [p.relative_to(bad_dir).as_posix() for p in bad_dir.rglob("*") if p.is_file()]
        self.assertIn(".env", find_sensitive_files(rels))
        self.assertEqual(len(find_private_paths({"path.txt": (bad_dir / "path.txt").read_text()})), 1)
        self.assertEqual(len(find_broken_links(bad_dir)), 1)

    def test_official_public_check_compatible(self):
        if not (ROOT / "delivery/public_check.py").is_file():
            self.skipTest("public_check.py not present")
        from delivery import public_check
        report = public_check.check(self.full, preflight=True)
        self.assertTrue(report["passed"], report)
        self.assertFalse(report["release_ready"])
        # The viewer has its own manifest but cannot be released as a source repository.
        self.assertEqual(verify_package_metadata(self.demo)["kind"], "demo")
        viewer = public_check.check(self.demo, preflight=True)
        self.assertFalse(viewer["passed"])
        self.assertIn("missing v1.py", viewer["errors"])
        self.assertEqual(viewer["checksums"], len(verify_package_metadata(self.demo)["files"]) + 1)

    def test_isolated_package_suite_blocks_original_workspace_reads(self):
        guard_dir = self.temp_base / "guard"
        guard_dir.mkdir(exist_ok=True)
        (guard_dir / "sitecustomize.py").write_text(GUARD, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(guard_dir)
        env["ROBOT_ARM_FORBIDDEN_ROOT"] = str(ROOT.resolve())
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        run = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", ISOLATED_CHECK],
            cwd=self.full, env=env, capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 0, f"STDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}")
        self.assertIn("OK", run.stderr)
        self.assertEqual(list(self.full.rglob("__pycache__")), [], "bytecode cache leaked into package")


if __name__ == "__main__":
    unittest.main()
