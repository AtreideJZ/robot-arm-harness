"""Unified command-line interface for the robot-arm Harness v1.0 delivery."""
import argparse
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from delivery.reproduce import (REPO_ROOT, project_cwd, run_audit, run_reproduce,
                                validate_new_output)

ROOT = REPO_ROOT


def build_parser():
    parser = argparse.ArgumentParser(
        prog="v1.py",
        description="Robot Arm Harness v1.0 unified demo, showcase, audit, reproduce and package CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="Generate the two-column pair replay/demo page.")
    mode = demo.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="Live mode: fresh local simulation (default).")
    mode.add_argument("--archive", action="store_true", help="Archive mode: replay frozen trajectories.")
    demo.add_argument("--out", type=Path, required=True, help="New output directory (never overwritten).")

    showcase = sub.add_parser("showcase", help="Generate the offline showcase index.html and manifest.json.")
    showcase.add_argument("--out", type=Path, required=True, help="New output directory.")

    for name, help_text in (
        ("audit", "Recompute grades/decisions offline from frozen inputs and verify 4.1 archive."),
        ("reproduce", "Run audit plus fresh 3.9 final batch and fresh 4.1 two-round physical runs."),
        ("package", "Build whitelisted full and demo open-source candidate directories."),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--out", type=Path, required=True, help="New output directory.")
    return parser


def _resolve_out(raw_out, caller_cwd):
    out = Path(raw_out)
    return (out.resolve() if out.is_absolute() else (Path(caller_cwd) / out).resolve())


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    caller_cwd = Path.cwd()
    out = _resolve_out(args.out, caller_cwd)

    try:
        if args.command == "demo":
            out = validate_new_output(out, ROOT)
            mode = "archive" if args.archive else "live"
            with project_cwd(ROOT):
                from delivery import pair
                seeds = pair.PAIR_SEEDS
                t0 = time.perf_counter()
                pair.generate(out, mode=mode, seeds=seeds)
            if not out.is_dir() or not any(out.iterdir()):
                raise RuntimeError(f"pair.generate did not populate output directory: {out}")
            kind = "实跑/现场模式（live：本地实时生成，零 API 调用）" if mode == "live" else "存档回放模式（archive：读取冻结轨迹回放，非新物理实跑）"
            elapsed = time.perf_counter() - t0
            print(f"[demo] {kind}; mode={mode}; pairs/seeds={len(seeds)}; elapsed={elapsed:.2f}s; out={out}", flush=True)
            return 0

        if args.command == "showcase":
            out = validate_new_output(out, ROOT)
            out.parent.mkdir(parents=True, exist_ok=True)
            with project_cwd(ROOT):
                from delivery import showcase
                t0 = time.perf_counter()
                showcase.generate(out)
            for name in ("index.html", "manifest.json"):
                if not (out / name).is_file():
                    raise RuntimeError(f"showcase.generate missing expected output: {out / name}")
            elapsed = time.perf_counter() - t0
            print(f"[showcase] 离线展示汇总（非新物理实跑、零 API 成本）; elapsed={elapsed:.2f}s; out={out / 'index.html'}", flush=True)
            return 0

        if args.command == "audit":
            out = validate_new_output(out, ROOT)
            with project_cwd(ROOT):
                run_audit(ROOT, out, progress=lambda msg: print(msg, flush=True))
            print(f"[audit] 离线复算完成（原始评分/选择/发布函数重算并比对正式档，核对 4.1 冻结证据；未重跑整套新物理，零 API 成本）", flush=True)
            return 0

        if args.command == "reproduce":
            out = validate_new_output(out, ROOT)
            with project_cwd(ROOT):
                run_reproduce(ROOT, out, progress=lambda msg: print(msg, flush=True))
            print(f"[reproduce] 完整物理复现完成（含 3.9 新跑 80 对/160 次、4.1 两轮新物理与 verify、前置 audit；零 API 成本）", flush=True)
            return 0

        if args.command == "package":
            from delivery.pack import build_packages
            summary = build_packages(out, root=ROOT)
            print(f"[package] 白名单打包完成（非实跑/复算）: full={summary['full']['path']} demo={summary['demo']['path']}", flush=True)
            return 0
    except Exception as exc:
        print(f"v1 {args.command} failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
