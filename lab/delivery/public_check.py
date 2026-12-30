"""Check a candidate repository before it is made public."""
import argparse
import gzip
import sys
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote


if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from delivery import pack


REQUIRED = (".gitattributes", ".gitignore", "arm.py", "delivery/public_check.py", "delivery/pack.py",
            "README.md", "LICENSE", "pyproject.toml", "uv.lock", "v1.py", "index.html",
            "docs/ARCHITECTURE.md", "docs/TECHNICAL_REPORT.md", "docs/QUICKSTART.md",
            "docs/REPRODUCING.md", "docs/PRESENTATION.md", "SHA256SUMS.txt")
TEXT_SUFFIXES = {".py", ".md", ".html", ".json", ".jsonl", ".toml", ".txt", ".in", ".js", ".lock", ".css"}
FORBIDDEN_NAMES = {".env", "id_rsa", "id_ed25519", "credentials.json"}
SECRET_PATTERNS = {
    "private-key": re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----"),
    "api-token": re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"),
    "authorization": re.compile(r"Authorization\s*:\s*Bearer\s+[A-Za-z0-9._-]{12,}", re.I),
}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.errors = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for key in ("src", "href"):
            value = attrs.get(key, "")
            if value.startswith(("../", "/", "file:")):
                self.errors.append(f"local link {tag}[{key}]={value}")
        if tag == "script" and attrs.get("src"):
            self.errors.append("external script")
        if tag == "link" and attrs.get("rel") in ("stylesheet", "preload", "modulepreload"):
            self.errors.append("external stylesheet or preload")
        if tag == "img" and attrs.get("src") and not attrs["src"].startswith("data:"):
            self.errors.append("non-embedded image")


def scan_text(text, relative, errors, private_terms=()):
    normalized = text.lower().replace(chr(92), "/")
    if any(needle in normalized for needle in pack._PRIVATE_NEEDLES):
        errors.append(f"{relative}: development-path")
    if any(needle in normalized for needle in private_terms):
        errors.append(f"{relative}: private-material")
    for category, pattern in SECRET_PATTERNS.items():
        if pattern.search(text):
            errors.append(f"{relative}: {category}")


def check_markdown_links(root, path, errors):
    text = path.read_text(encoding="utf-8")
    for match in re.finditer(r"!?\[[^\]]*\]\(([^)]+)\)", text):
        target = match.group(1).strip().strip("<>").split("#", 1)[0]
        if not target or target.startswith(("https://", "http://", "mailto:")):
            continue
        target = unquote(target)
        resolved = (path.parent / target).resolve()
        if root not in (resolved, *resolved.parents):
            errors.append(f"{path.relative_to(root).as_posix()}: link leaves repository: {target}")
        elif not resolved.exists():
            errors.append(f"{path.relative_to(root).as_posix()}: missing link: {target}")


def verify_acceptance(root, manifest):
    key = "validation/summary.json"
    summary = json.loads((root / key).read_bytes(), object_pairs_hook=pack.unique_object)
    payload = {k: v for k, v in manifest["files"].items() if k != key}
    bound = summary["validated_package"]
    tests, run = summary["tests"], summary["reproduce"]
    a, b = run["phase3_9"], run["phase4_1"]
    if not (
        summary["schema"] == "robot-arm-harness-public-acceptance-v1"
        and summary["status"] == "passed" and summary["source_tree_unchanged"] is True
        and summary["isolation"]["enabled"] is True and summary["isolation"]["probe"] == "passed"
        and summary["isolation"]["development_tree_reads"] == "denied"
        and bound["payload_digest_tree_sha256"] == pack.payload_digest(payload)
        and bound["payload_files"] == len(payload)
        and bound["payload_bytes"] == sum(v["bytes"] for v in payload.values())
        and all(summary[k]["returncode"] == 0 for k in
                ("clean_environment", "tests", "showcase", "live_demo", "reproduce"))
        and type(tests["count"]) is int and tests["count"] == tests["passed"] > 0
        and run["passed"] is True and run["mode"] == "full_offline_physical_reproduction"
        and a["replay_exact"] is True and a["episodes"] == a["replay_episodes"] == 160
        and (a["current"], a["candidate"], a["gained"], a["lost"], a["extra_steps"],
             a["replay_observations"]) == (69, 80, 11, 0, 124, 12036)
        and b["physical_executions"] == b["physical_replays"] == 1560 and b["prefix_checks"] == 240
        and b["controlled_placement"] == [94, 109, 120] and b["winners"] == ["tie", "tie"]
        and summary["browser"]["passed"] is True
    ):
        raise ValueError("Acceptance evidence or validated payload mismatch")


def check(root, *, preflight=False, private_terms=()):
    private_terms = tuple(t.strip().lower().replace(chr(92), "/") for t in private_terms if t.strip())
    root = root.resolve()
    errors, warnings = [], []
    if not root.is_dir():
        raise ValueError("Repository directory is required")
    for name in REQUIRED:
        if not (root / name).is_file() or not (root / name).stat().st_size:
            errors.append(f"missing {name}")
    files = [p for p in pack.package_paths(root) if p.is_file() or p.is_symlink()]
    scanned = 0
    for path in files:
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            errors.append(f"{relative}: symbolic link")
            continue
        scan_text(relative, relative, errors, private_terms)
        lower = path.name.lower()
        parts = {part.lower() for part in path.relative_to(root).parts}
        if lower in FORBIDDEN_NAMES or lower.endswith((".pem", ".p12", ".pfx")) or \
                lower.startswith(".env.") or parts & {".venv", "__pycache__", ".pytest_cache"}:
            errors.append(f"{relative}: forbidden file or cache")
        if path.stat().st_size > 100 * 1024 * 1024:
            errors.append(f"{relative}: exceeds GitHub's 100 MB file limit")
        suffix = path.suffix.lower()
        try:
            if suffix in TEXT_SUFFIXES or path.name in (".gitignore", ".gitattributes", "LICENSE", "SHA256SUMS"):
                text = path.read_text(encoding="utf-8")
                scanned += len(text.encode("utf-8"))
                scan_text(text, relative, errors, private_terms)
                if suffix == ".md":
                    check_markdown_links(root, path, errors)
            elif suffix == ".gz":
                with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
                    for line in stream:
                        scanned += len(line)
                        scan_text(line, relative, errors, private_terms)
        except (OSError, UnicodeError, gzip.BadGzipFile) as error:
            errors.append(f"{relative}: cannot inspect: {error}")
    gitignore = root / ".gitignore"
    if gitignore.is_file():
        ignored = {line.strip() for line in gitignore.read_text(encoding="utf-8").splitlines()}
        if ignored & {"results/", "/results/", "results"}:
            errors.append(".gitignore excludes required evidence")
    else:
        warnings.append("no .gitignore")
    for name in ("index.html",):
        path = root / name
        if path.is_file():
            parser = Links()
            parser.feed(path.read_text(encoding="utf-8"))
            errors.extend(f"{name}: {error}" for error in parser.errors)
    checked = 0
    try:
        manifest = pack.verify_package_metadata(root)
        checked = manifest["file_count"] + 1
        if manifest["kind"] != "full" or (root / ".gitattributes").read_bytes() != pack.GIT_ATTRIBUTES:
            raise ValueError("Expected full repository with byte-preserving .gitattributes")
        if not preflight or (root / "validation/summary.json").exists():
            verify_acceptance(root, manifest)
            if not set(pack.results_whitelist_paths()).issubset(manifest["files"]):
                raise ValueError("Missing frozen results")
    except (ValueError, OSError, KeyError, TypeError) as error:
        errors.append(f"package or validation/summary.json: {error}")
    return dict(schema="robot-arm-harness-public-check-v1", passed=not errors,
                mode="preflight" if preflight else "release", release_ready=not errors and not preflight,
                files=len(files), scanned_text_bytes=scanned, checksums=checked,
                errors=sorted(set(errors)), warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--preflight", action="store_true", help="Allow absent acceptance before validation")
    parser.add_argument("--private-terms", type=Path, help="External UTF-8 file, one term per line")
    args = parser.parse_args()
    terms = ()
    if args.private_terms:
        if args.private_terms.resolve().is_relative_to(args.root.resolve()):
            parser.error("Private terms must be stored outside the candidate")
        terms = args.private_terms.read_text(encoding="utf-8-sig").splitlines()
    report = check(args.root, preflight=args.preflight, private_terms=terms)
    if args.out:
        if args.out.exists():
            raise FileExistsError(args.out)
        args.out.mkdir(parents=True)
        (args.out / "public-check.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
