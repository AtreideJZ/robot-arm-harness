import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from delivery.acceptance import GUARD, digest_tree


class AcceptanceTests(unittest.TestCase):
    def test_tree_digest_detects_changes_and_ignores_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("one", encoding="utf-8")
            (root / ".venv").mkdir()
            (root / ".venv" / "ignored.txt").write_text("two", encoding="utf-8")
            before = digest_tree(root)
            self.assertEqual(list(before), ["a.txt"])
            (root / "a.txt").write_text("changed", encoding="utf-8")
            self.assertNotEqual(before, digest_tree(root))

    def test_guard_blocks_only_the_development_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            development = root / "development"
            development.mkdir()
            (development / "marker.txt").write_text("development", encoding="utf-8")
            clean = root / "clean"
            clean.mkdir()
            (clean / "marker.txt").write_text("clean", encoding="utf-8")
            guard = root / "guard"
            guard.mkdir()
            (guard / "sitecustomize.py").write_text(GUARD, encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONPATH"] = str(guard)
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env["ROBOT_ARM_FORBIDDEN_ROOT"] = str(development)
            blocked = subprocess.run(
                [sys.executable, "-B", "-c",
                 f"from pathlib import Path; Path(r'{development / 'marker.txt'}').read_text()"],
                env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("Forbidden original-workspace access", blocked.stderr)
            allowed = subprocess.run(
                [sys.executable, "-B", "-c",
                 f"from pathlib import Path; print(Path(r'{clean / 'marker.txt'}').read_text())"],
                env=env, capture_output=True, text=True, check=False)
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertEqual(allowed.stdout.strip(), "clean")


if __name__ == "__main__":
    unittest.main()
