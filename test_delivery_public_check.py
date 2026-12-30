import shutil
import subprocess
from delivery import pack
import json
from pathlib import Path
import tempfile
import unittest

from delivery.public_check import REQUIRED, check


def make_candidate(root):
    for name in REQUIRED:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html></html>" if name == "index.html" else name,
                        encoding="utf-8")
    (root / ".gitignore").write_text(".venv/\n__pycache__/\n", encoding="utf-8")
    (root / ".gitattributes").write_bytes(pack.GIT_ATTRIBUTES)
    seal(root)


def seal(root):
    pack._write_package_metadata(root, "test", "full", {}, {}, root)


class PublicCheckTests(unittest.TestCase):
    def test_clean_candidate_and_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            report = check(root, preflight=True)
            self.assertFalse(report["release_ready"])
            self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False))
            self.assertGreater(report["checksums"], len(REQUIRED) - 1)

    def test_rejects_private_paths_credentials_and_ignored_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            (root / "README.md").write_text("C:/Us" + "ers/fictional/private", encoding="utf-8")
            (root / "credentials.json").write_text("{}", encoding="utf-8")
            (root / ".gitignore").write_text("results/\n", encoding="utf-8")
            report = check(root)
            self.assertFalse(report["passed"])
            self.assertTrue(any("development-path" in e for e in report["errors"]))
            self.assertTrue(any("credentials.json" in e for e in report["errors"]))
            self.assertTrue(any("required evidence" in e for e in report["errors"]))

    def test_absent_or_placeholder_validation_is_not_a_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            self.assertFalse(check(root)["passed"])
            (root / "validation").mkdir()
            (root / "validation/summary.json").write_text('{"status":"passed"}')
            seal(root)
            self.assertFalse(check(root, preflight=True)["passed"])

    def test_incomplete_duplicate_or_unsafe_sums(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            lines = (root / "SHA256SUMS").read_bytes().splitlines(True)
            for case in ([], lines[:-1], lines + lines[:1], lines + [b"0" * 64 + b"  ../outside\n"]):
                for name in ("SHA256SUMS", "SHA256SUMS.txt"):
                    (root / name).write_bytes(b"".join(case))
                self.assertFalse(check(root, preflight=True)["passed"])

    def test_extra_file_and_conflicting_sums(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            (root / "extra.txt").write_text("unlisted")
            self.assertFalse(check(root, preflight=True)["passed"])
            seal(root)
            (root / "SHA256SUMS").write_bytes(b"")
            self.assertFalse(check(root, preflight=True)["passed"])

    def test_local_private_terms_and_missing_git_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            (root / "extra.in").write_text("EXAMPLE-internal-term")
            seal(root)
            self.assertTrue(check(root, preflight=True)["passed"])
            result = check(root, preflight=True, private_terms=["example-internal-term"])
            self.assertIn("extra.in: private-material", result["errors"])
            (root / ".gitattributes").write_bytes(b"* text=auto\n")
            seal(root)
            self.assertFalse(check(root, preflight=True)["passed"])

    @unittest.skipUnless(shutil.which("git"), "Git unavailable")
    def test_git_checkout_keeps_mixed_line_endings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            make_candidate(root)
            (root / "mixed.jsonl").write_bytes(b"{}\r\n{}\n")
            seal(root)
            dest = Path(tmp) / "checkout"
            for args in (["init", "-q"], ["add", "."],
                         ["checkout-index", "--all", "--prefix=" + dest.as_posix() + "/"]):
                subprocess.run(["git", "-c", "core.autocrlf=true", *args], cwd=root,
                               check=True, capture_output=True)
            self.assertTrue(check(dest, preflight=True)["passed"])

    def test_rejects_external_runtime_dependencies_and_checksum_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_candidate(root)
            (root / "index.html").write_text(
                '<html><script src="https://example.invalid/x.js"></script>'
                '<a href="../private.json">private</a></html>', encoding="utf-8")
            (root / "README.md").write_text("[missing](docs/missing.md)", encoding="utf-8")
            report = check(root)
            self.assertFalse(report["passed"])
            self.assertTrue(any("external script" in e for e in report["errors"]))
            self.assertTrue(any("local link" in e for e in report["errors"]))
            self.assertTrue(any("checksum mismatch" in e for e in report["errors"]))
            self.assertTrue(any("missing link" in e for e in report["errors"]))


if __name__ == "__main__":
    unittest.main()
