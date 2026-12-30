"""Rebuild and exercise a packaged repository without reading the development tree."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


GUARD = '''import os
import sys

_forbidden = os.environ.get("ROBOT_ARM_FORBIDDEN_ROOT")
if _forbidden:
    _forbidden = os.path.normcase(os.path.abspath(_forbidden))
    def _hook(event, args):
        if event not in {"open", "io.open", "os.open", "os.listdir", "os.scandir", "os.stat"}:
            return
        if not args or not isinstance(args[0], (str, bytes, os.PathLike)):
            return
        path = os.path.normcase(os.path.abspath(os.fsdecode(args[0])))
        if path == _forbidden or path.startswith(_forbidden + os.sep):
            raise PermissionError("Forbidden original-workspace access: " + os.fsdecode(args[0]))
    sys.addaudithook(_hook)
'''


def digest_tree(root):
    entries = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        entries[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--development-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--skip-reproduce", action="store_true")
    args = parser.parse_args()
    candidate = args.candidate.resolve()
    development = args.development_root.resolve()
    out = args.out.resolve()
    if not candidate.is_dir() or not (candidate / "v1.py").is_file():
        raise ValueError("Candidate must be a packaged repository")
    if development == candidate or development in candidate.parents:
        raise ValueError("Candidate must be outside the development root")
    if out.exists():
        raise FileExistsError(out)
    out.mkdir(parents=True)
    repository = out / "repository"
    logs = out / "logs"
    logs.mkdir()
    shutil.copytree(candidate, repository)
    expected = digest_tree(candidate)
    if digest_tree(repository) != expected:
        raise AssertionError("Clean copy differs from candidate")
    started = time.perf_counter()
    python = repository / ".venv" / "Scripts" / "python.exe"
    if os.name != "nt":
        python = repository / ".venv" / "bin" / "python"
    records = []
    probe_passed = False
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    def run(name, command, env=env, expect_failure=False):
        print(name, flush=True)
        begin = time.perf_counter()
        with (logs / f"{name}.txt").open("w", encoding="utf-8") as stream:
            stream.write("COMMAND " + " ".join(map(str, command)) + "\n")
            stream.flush()
            result = subprocess.run(list(map(str, command)), cwd=repository, env=env,
                                    stdout=stream, stderr=subprocess.STDOUT, check=False)
        record = dict(name=name, command=list(map(str, command)), returncode=result.returncode,
                      wall_seconds=time.perf_counter() - begin)
        records.append(record)
        if expect_failure:
            output = (logs / f"{name}.txt").read_text(encoding="utf-8")
            if result.returncode == 0 or "Forbidden original-workspace access" not in output:
                raise AssertionError("Isolation guard did not block a development-tree read")
        elif result.returncode:
            raise RuntimeError(f"{name} failed; see logs/{name}.txt")

    try:
        run("environment", ["uv", "sync", "--locked", "--python", "3.11"])
        guard = out / "guard"
        guard.mkdir()
        (guard / "sitecustomize.py").write_text(GUARD, encoding="utf-8")
        isolated = env.copy()
        isolated["PYTHONPATH"] = str(guard)
        isolated["ROBOT_ARM_FORBIDDEN_ROOT"] = str(development)
        probe = "from pathlib import Path; Path(r'" + str(development / "pyproject.toml") + "').read_text()"
        run("isolation-probe", [python, "-B", "-X", "utf8", "-c", probe], isolated, True)
        probe_passed = True
        run("tests", [python, "-B", "-X", "utf8", "-m", "unittest", "discover", "-v"], isolated)
        run("showcase", [python, "-B", "-X", "utf8", "v1.py", "showcase",
                         "--out", out / "showcase"], isolated)
        run("demo", [python, "-B", "-X", "utf8", "v1.py", "demo", "--live",
                     "--out", out / "demo"], isolated)
        if not args.skip_reproduce:
            run("reproduce", [python, "-B", "-X", "utf8", "v1.py", "reproduce",
                              "--out", out / "reproduce"], isolated)
        status = "passed"
    except Exception as error:
        records.append(dict(name="acceptance", error=str(error)))
        status = "failed"
        raise
    finally:
        summary = dict(schema="robot-arm-harness-clean-acceptance-v1", status=status,
                       created=datetime.now(timezone.utc).isoformat(),
                       python=sys.version, platform=sys.platform,
                       repository_files=len(expected),
                       repository_bytes=sum((candidate / name).stat().st_size for name in expected),
                       source_tree_unchanged=digest_tree(repository) == expected,
                       isolation=dict(enabled=True, development_tree_reads="denied",
                                      probe="passed" if probe_passed else "not_passed"),
                       reproduce=not args.skip_reproduce,
                       wall_seconds=time.perf_counter() - started, commands=records)
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    print(out / "summary.json", flush=True)


if __name__ == "__main__":
    main()
