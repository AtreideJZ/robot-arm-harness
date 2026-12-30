"""Explicit-whitelist packaging for the open-source v1.0 candidate repository."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]

MIT_LICENSE = """MIT License

Copyright (c) 2026 AtreideJZ

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

FULL_TESTS = (
    "test_capability.py",
    "test_evolution.py",
    "test_generation.py",
    "test_feedback.py",
    "test_lower.py",
    "test_delivery_pair.py",
    "test_delivery_showcase.py",
    "test_delivery_reproduce.py",
    "test_delivery_pack.py",
    "test_delivery_acceptance.py",
    "test_delivery_public_check.py",
)

FEEDBACK_BATCH_FILES = (
    "design.json", "first.json", "second.json", "cases.jsonl", "verification.json", "audit.json",
    "wave0.json", "wave1.json", "wave2.json",
    "wave0.jsonl.gz", "wave1.jsonl.gz", "wave2.jsonl.gz",
    "wave0-receipt.json", "wave1-receipt.json", "wave2-receipt.json",
)

RESULT_FILE_MAP = {
    "phase2-4-sweep": ("verification.json",),
    "phase3-2-3-grade": ("verification.json",),
    "phase3-2-3-runs": ("raw.jsonl.gz", "receipt.json"),
    "phase3-3-design": ("protocol.json",),
    "phase3-3-candidate": ("candidate.json",),
    "phase3-4-design": ("protocol.json",),
    "phase3-4-release": ("assessment.json",),
    "phase3-5-design": ("rules.json", "protocol.json"),
    "phase3-5-runs": ("manifest.json", "receipt.json", "raw.jsonl.gz"),
    "phase3-5-grade": ("verification.json",),
    "phase3-5-1-design": ("rules.json", "protocol.json"),
    "phase3-5-1-runs": ("manifest.json", "receipt.json", "raw.jsonl.gz"),
    "phase3-5-1-grade": ("verification.json",),
    "phase3-5-retro": ("summary.json",),
    "phase3-5-2-grade": ("verification.json",),
    "phase3-6-6-check": ("design.json", "cases.jsonl", "wave0.jsonl.gz"),
    "phase3-6-8-check": ("design.json", "verification.json"),
    "phase3-7-design": ("design.json", "receipt.json"),
    "phase3-7-pilot-design": ("design.json", "receipt.json"),
    "phase3-7-runs": ("manifest.json", "receipt.json", "raw.jsonl.gz"),
    "phase3-7-grade": ("cases.jsonl", "verification.json"),
    "phase3-7-followup": ("verification.json", "diagnostic.jsonl.gz"),
    "phase3-7-audit": ("recount.json",),
    "phase3-7-replay": ("verification.json",),
    "phase3-8-profile": ("profile.json", "decision.json"),
    "phase3-8-candidate": ("candidate.json", "evaluation.json"),
    "phase3-8-safety-validation": ("verification.json",),
    "phase3-8-release": ("assessment.json",),
    "phase3-8-audit": ("recount.json",),
    "phase3-8-test-design": ("design.json", "receipt.json", "candidate.json"),
    "phase3-8-validation-design": ("design.json", "receipt.json", "candidate.json"),
    "phase3-8-validation-grade": ("cases.jsonl", "verification.json"),
    "phase3-8-train-grade": ("cases.jsonl", "verification.json"),
    "phase3-8-train-runs": ("manifest.json", "receipt.json", "raw.jsonl.gz"),
    "phase3-8-validation-runs": ("manifest.json", "receipt.json", "raw.jsonl.gz"),
    "phase3-8-train-replay": ("verification.json",),
    "phase3-8-validation-replay": ("verification.json",),
    "phase3-9-rule": ("rule.json",),
    "phase3-9-comparison-v2": ("comparison.json",),
    "phase3-9-release-v2": ("assessment.json",),
    "phase3-9-audit": ("recount.json",),
    "phase3-9-targeted-design": ("design.json", "receipt.json", "rule.json", "candidate.json"),
    "phase3-9-targeted-grade-v2": ("cases.jsonl", "verification.json"),
    "phase3-9-targeted-replay": ("verification.json",),
    "phase3-9-targeted-runs": ("manifest.json", "receipt.json", "raw.jsonl.gz"),
    "phase3-9-final-design": ("design.json", "receipt.json", "rule.json", "candidate.json"),
    "phase3-9-final-grade-v2": ("cases.jsonl", "verification.json"),
    "phase3-9-final-replay": ("verification.json",),
    "phase3-9-final-runs": ("manifest.json", "raw.jsonl.gz", "receipt.json"),
    "phase4-0-train-v10": ("cases.jsonl",),
    "phase4-0-1-v2/final": ("design.json",),
    "phase4-0-1-v2/release": ("assessment.json",),
    "phase4-1": ("manifest.json", "versions.json", "assessment.json", "recount.json",
                 "sensitivity.json", "overview.html"),
    **{f"phase4-1/{name}": FEEDBACK_BATCH_FILES
       for name in ("r1-targeted", "r1-random", "r2-targeted", "r2-random", "final")},
}

SENSITIVE_PARTS = {".env", ".venv", "__pycache__", ".git", ".hg", ".svn", "node_modules",
                   ".uvcache", ".pytest_cache"}
FORBIDDEN_NAMES = {".env", "id_rsa", "id_ed25519", "credentials.json"}
FORBIDDEN_SUFFIXES = {".pyc", ".pyo", ".mp4", ".mov", ".avi", ".pem", ".p12", ".pfx"}
_PRIVATE_NEEDLES = ("/us" + "ers/", "/ho" + "me/")
GIT_ATTRIBUTES = b"* -text\n"
PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----")
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


def results_whitelist_paths():
    paths = []
    for folder, files in sorted(RESULT_FILE_MAP.items()):
        for name in files:
            paths.append(f"results/{folder}/{name}")
    return sorted(paths)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def _add_source(mapping, dest_rel, source):
    dest_rel = Path(dest_rel).as_posix()
    if dest_rel.startswith("/") or ".." in dest_rel.split("/"):
        raise ValueError(f"Unsafe destination relative path: {dest_rel}")
    if dest_rel in mapping:
        raise ValueError(f"Duplicate package destination: {dest_rel}")
    mapping[dest_rel] = Path(source)


def collect_full_sources(root=ROOT):
    root = Path(root).resolve()
    sources = {}
    for path in sorted(root.glob("*.py")):
        if path.is_file() and not path.name.startswith("test_"):
            _add_source(sources, path.name, path)
    for name in ("pyproject.toml", "uv.lock"):
        if (root / name).is_file():
            _add_source(sources, name, root / name)
    if (root / "harness").is_dir():
        for path in sorted((root / "harness").rglob("*.py")):
            if path.is_file():
                _add_source(sources, path.relative_to(root).as_posix(), path)
    delivery_dir = root / "delivery"
    if delivery_dir.is_dir():
        for path in sorted(delivery_dir.iterdir()):
            if (path.is_file() and not path.name.startswith(("test_", "."))
                    and path.suffix != ".pyc"):
                _add_source(sources, f"delivery/{path.name}", path)
    docs_dir = delivery_dir / "docs"
    doc_files = []
    if docs_dir.is_dir():
        for path in sorted(docs_dir.rglob("*")):
            if path.is_file() and not any(part.startswith(".") for part in path.relative_to(docs_dir).parts):
                rel = path.relative_to(docs_dir).as_posix()
                _add_source(sources, f"docs/{rel}", path)
                _add_source(sources, rel, path)
                _add_source(sources, f"delivery/docs/{rel}", path)
                doc_files.append(path)
    for name in FULL_TESTS:
        _add_source(sources, name, root / name)
    for rel in results_whitelist_paths():
        _add_source(sources, rel, root / rel)
    missing = sorted(rel for rel, source in sources.items() if not source.is_file())
    if not doc_files:
        missing.append("delivery/docs/*.md")
    if missing:
        raise FileNotFoundError(f"Whitelist sources missing ({len(missing)}): {sorted(missing)[:10]}")
    return sources


def _generate_showcase_html(root):
    from delivery import showcase
    from delivery.reproduce import project_cwd
    tmp = Path(tempfile.mkdtemp(dir=Path(root).resolve().parent, prefix="v1-showcase-build-"))
    try:
        with project_cwd(root):
            showcase.generate(tmp / "out")
        html_path = tmp / "out" / "index.html"
        if not html_path.is_file():
            raise FileNotFoundError(f"showcase.generate did not write {html_path}")
        return html_path.read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _markdown_targets(text):
    targets = []
    for raw in MD_LINK_RE.findall(text):
        target = raw.strip()
        if target.startswith("<") and ">" in target:
            target = target[1:target.index(">")]
        else:
            target = target.split()[0] if target.split() else target
        if not target or target.startswith(("#", "http://", "https://", "mailto:", "data:")):
            continue
        target = urllib.parse.unquote(target.split("#", 1)[0].split("?", 1)[0])
        if target:
            targets.append(target)
    return targets


def _demo_doc_files(root):
    docs_dir = Path(root) / "delivery" / "docs"
    starts = [name for name in ("README.md", "QUICKSTART.md", "PRESENTATION.md") if (docs_dir / name).is_file()]
    if "PRESENTATION.md" not in starts:
        for path in sorted(docs_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            if "\u4e94\u5206\u949f" in text or "5 \u5206\u949f" in text:
                starts.append(path.name)
    if not starts:
        raise FileNotFoundError(f"No quickstart/presentation docs found in {docs_dir}")
    chosen, queue = [], list(starts)
    seen = set()
    while queue:
        name = queue.pop(0)
        if name in seen or not (docs_dir / name).is_file():
            continue
        seen.add(name)
        chosen.append(name)
        text = (docs_dir / name).read_text(encoding="utf-8")
        for target in _markdown_targets(text):
            candidate = (docs_dir / target).resolve()
            if candidate.is_file() and candidate.is_relative_to(docs_dir.resolve()) and target not in seen:
                queue.append(Path(target).as_posix())
    return sorted(set(chosen))


def find_sensitive_files(relpaths):
    bad = []
    for rel in relpaths:
        name_parts = rel.split("/")
        lowered = [p.lower() for p in name_parts]
        hit_part = any(p in SENSITIVE_PARTS or p.startswith(".env.") for p in lowered)
        hit_name = lowered[-1] in FORBIDDEN_NAMES
        if hit_part or hit_name or Path(rel).suffix.lower() in FORBIDDEN_SUFFIXES:
            bad.append(rel)
    return sorted(bad)


def find_private_paths(texts):
    hits = []
    for rel, text in sorted(texts.items()):
        lowered = text.lower().replace(chr(92), "/")
        found = next((needle for needle in _PRIVATE_NEEDLES if needle in lowered), None)
        key_match = PRIVATE_KEY_RE.search(text)
        if found is not None or key_match is not None:
            label = found if found is not None else "private-key-block"
            pos = lowered.index(found) if found is not None else key_match.start()
            line_no = text.count("\n", 0, pos) + 1
            hits.append(dict(path=rel, line=line_no, match=label))
    return hits


def find_broken_links(package_dir):
    package_dir = Path(package_dir)
    broken = []
    for md in sorted(package_dir.rglob("*.md")):
        text = md.read_text(encoding="utf-8")
        for target in _markdown_targets(text):
            candidate = (md.parent / target).resolve()
            if not candidate.exists():
                broken.append(dict(file=md.relative_to(package_dir).as_posix(), target=target))
    return broken


def _write_package_metadata(pkg_dir, name, kind, sources, generated_bytes, source_root, extra_info=None):
    entries = {}
    file_sources = {}
    meta_names = {"package_manifest.json", "SHA256SUMS", "SHA256SUMS.txt"}
    for rel in sorted(p for p in pkg_dir.rglob("*") if p.is_file() and p.name not in meta_names):
        rel_posix = rel.relative_to(pkg_dir).as_posix()
        size = rel.stat().st_size
        entries[rel_posix] = dict(sha256=sha256_file(rel), bytes=size)
        if rel_posix in sources:
            file_sources[rel_posix] = sources[rel_posix].relative_to(source_root).as_posix()
        elif rel_posix in generated_bytes:
            file_sources[rel_posix] = "generated"
        else:
            file_sources[rel_posix] = "copied"
    payload_count = len(entries)
    payload_bytes = sum(v["bytes"] for v in entries.values())
    manifest = dict(
        schema="robot-arm-harness-package-manifest-v1",
        name=name, kind=kind,
        created=datetime.now(timezone.utc).isoformat(),
        count_scope="payload files (excludes package_manifest.json, SHA256SUMS and SHA256SUMS.txt)",
        file_count=payload_count,
        total_bytes=payload_bytes,
        package_file_count=payload_count + 3,
        files=entries,
        file_sources=file_sources,
        input_source_hashes={
            "pyproject.toml": sha256_file(source_root / "pyproject.toml") if (source_root / "pyproject.toml").is_file() else None,
            "uv.lock": sha256_file(source_root / "uv.lock") if (source_root / "uv.lock").is_file() else None,
            "arm.py": sha256_file(source_root / "arm.py") if (source_root / "arm.py").is_file() else None,
            "payload_digest_tree_sha256": payload_digest(entries),
        },
        exclusions=[".env", ".venv", "__pycache__", ".git", "videos", "private discussions", "unrelated legacy results"],
        extra=extra_info or {},
    )
    (pkg_dir / "package_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = []
    sum_names = {"SHA256SUMS", "SHA256SUMS.txt"}
    for path in sorted(p for p in pkg_dir.rglob("*") if p.is_file() and p.name not in sum_names):
        rel_posix = path.relative_to(pkg_dir).as_posix()
        lines.append(f"{sha256_file(path)}  {rel_posix}")
    sums_text = "\n".join(lines) + "\n"
    (pkg_dir / "SHA256SUMS").write_text(sums_text, encoding="utf-8")
    (pkg_dir / "SHA256SUMS.txt").write_text(sums_text, encoding="utf-8")
    return manifest


def _populate(pkg_dir, sources, generated):
    pkg_dir.mkdir(parents=True, exist_ok=False)
    for rel in sorted(set(sources) | set(generated)):
        dest = pkg_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if rel in generated:
            dest.write_bytes(generated[rel])
        else:
            shutil.copyfile(sources[rel], dest)


def payload_digest(entries):
    material = "\n".join(f"{k}:{v['sha256']}" for k, v in sorted(entries.items()))
    return sha256_bytes(material.encode("utf-8"))


def unique_object(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate JSON field")
    return obj


def package_paths(root):
    for path in root.rglob("*"):
        if path.relative_to(root).parts[0] != ".git":
            yield path


def verify_package_metadata(pkg_dir):
    root = Path(pkg_dir)
    paths = list(package_paths(root))
    if any(p.is_symlink() or p.resolve() != p.absolute() for p in paths):
        raise ValueError("Links are not allowed in packages")
    sums = (root / "SHA256SUMS.txt").read_bytes()
    if not sums.strip() or sums != (root / "SHA256SUMS").read_bytes():
        raise ValueError("Empty or inconsistent SHA256SUMS copies")
    listed = {}
    for line in sums.decode("utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match or match[2] in listed:
            raise ValueError("Malformed or duplicate SHA256SUMS entry")
        listed[match[2]] = match[1]
    actual = {p.relative_to(root).as_posix(): p for p in paths if p.is_file()}
    if set(listed) != actual.keys() - {"SHA256SUMS", "SHA256SUMS.txt"}:
        raise ValueError("SHA256SUMS file set does not match package contents")
    for name, digest in listed.items():
        if sha256_file(actual[name]) != digest:
            raise ValueError(f"{name}: checksum mismatch")
    manifest = json.loads((root / "package_manifest.json").read_bytes(), object_pairs_hook=unique_object)
    payload = {k: dict(sha256=v, bytes=actual[k].stat().st_size)
               for k, v in listed.items() if k != "package_manifest.json"}
    if (not payload or not isinstance(manifest, dict)
            or manifest.get("schema") != "robot-arm-harness-package-manifest-v1"
            or manifest.get("files") != payload
            or manifest.get("file_count") != len(payload)
            or manifest.get("package_file_count") != len(actual)
            or manifest.get("total_bytes") != sum(v["bytes"] for v in payload.values())
            or not isinstance(manifest.get("input_source_hashes"), dict)
            or manifest["input_source_hashes"].get("payload_digest_tree_sha256") != payload_digest(payload)):
        raise ValueError("Manifest does not match package contents")
    return manifest


def build_packages(out_dir, root=ROOT, showcase_html=None):
    from delivery.reproduce import validate_new_output
    root = Path(root).resolve()
    out_dir = validate_new_output(out_dir, root)
    sources = collect_full_sources(root)
    if showcase_html is None:
        showcase_html = _generate_showcase_html(root)
    gitignore = b".env\n.venv/\n__pycache__/\n*.py[cod]\n.pytest_cache/\n/out-*/\n"
    generated_full = {"LICENSE": MIT_LICENSE.encode("utf-8"), "index.html": showcase_html,
                      ".gitignore": gitignore, ".gitattributes": GIT_ATTRIBUTES}
    for rel, data in generated_full.items():
        if rel in sources:
            raise ValueError(f"Generated file collides with source mapping: {rel}")

    demo_names = _demo_doc_files(root)
    demo_sources = {}
    docs_dir = root / "delivery" / "docs"
    for name in demo_names:
        demo_sources[name] = docs_dir / name

    out_dir.mkdir(parents=True)
    try:
        full_dir = out_dir / "robot-arm-harness-v1.0"
        demo_dir = out_dir / "robot-arm-harness-v1.0-demo"
        _populate(full_dir, sources, generated_full)
        demo_generated = {"index.html": showcase_html, "LICENSE": MIT_LICENSE.encode("utf-8")}
        _populate(demo_dir, demo_sources, demo_generated)

        full_manifest = _write_package_metadata(
            full_dir, "robot-arm-harness-v1.0", "full", sources, generated_full, root,
            extra_info={"tests": list(FULL_TESTS), "results_whitelist_count": len(results_whitelist_paths())})
        demo_manifest = _write_package_metadata(
            demo_dir, "robot-arm-harness-v1.0-demo", "demo", demo_sources, demo_generated, root)
        verify_package_metadata(full_dir)
        verify_package_metadata(demo_dir)
    except Exception:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise

    summary = dict(
        schema="robot-arm-harness-package-summary-v1",
        created=datetime.now(timezone.utc).isoformat(),
        full=dict(path=str(full_dir), file_count=full_manifest["file_count"], total_bytes=full_manifest["total_bytes"],
                  manifest_sha256=sha256_file(full_dir / "package_manifest.json"),
                  sha256sums_sha256=sha256_file(full_dir / "SHA256SUMS.txt")),
        demo=dict(path=str(demo_dir), file_count=demo_manifest["file_count"], total_bytes=demo_manifest["total_bytes"],
                  manifest_sha256=sha256_file(demo_dir / "package_manifest.json"),
                  sha256sums_sha256=sha256_file(demo_dir / "SHA256SUMS.txt")),
        results_whitelist_files=len(results_whitelist_paths()),
        api_cost=dict(api_calls=0, cost=0.0, currency="CNY"),
    )
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary
