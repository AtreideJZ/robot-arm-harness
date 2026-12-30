"""3.9 compare ordinary and targeted task generation at the same execution budget."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import write_json

ORDINARY = Path("results/phase3-8-validation-grade")


def compare(ordinary, targeted, out):
    base = read(ordinary/"verification.json")
    new = read(targeted/"verification.json")
    if base["candidate_sha256"] != new["candidate_sha256"]:
        raise ValueError("Different candidates")
    ordinary_cells = sum(0 < v["current"] < 8 for v in base["current_tasks"].values())
    ordinary_failures = 80-base["total"]["current"]
    comparison = dict(
        ordinary=dict(episodes=160, baseline_failures=ordinary_failures,
                      mixed_cells=ordinary_cells, gained=base["total"]["gained"],
                      lost=base["total"]["lost"], extra_steps=base["total"]["extra_steps"]),
        targeted=dict(episodes=160, baseline_failures=80-new["total"]["current"],
                      mixed_cells=new["discrimination"]["mixed_cells"],
                      gained=new["total"]["gained"], lost=new["total"]["lost"],
                      extra_steps=new["total"]["extra_steps"]))
    comparison["targeted_cells"] = new["cells"]
    discriminative = (comparison["targeted"]["baseline_failures"] > ordinary_failures
                      and comparison["targeted"]["mixed_cells"] > ordinary_cells)
    passed = discriminative and new["total"]["gained"] > 0 and new["total"]["lost"] == 0
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"comparison.json", dict(schema="fetch-targeted-generation-comparison-v1",
               ordinary_sha256=digest(ordinary/"verification.json"),
               targeted_sha256=digest(targeted/"verification.json"),
               comparison=comparison, discriminative=discriminative, passed=passed,
               rule="Targeted tasks must produce more baseline failures and mixed cells than ordinary tasks; "
                    "candidate must also gain with zero losses before final authorization"))
    print(comparison, "discriminative", discriminative, "passed", passed, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targeted", type=Path, required=True)
    parser.add_argument("--ordinary", type=Path, default=ORDINARY)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    compare(args.ordinary, args.targeted, args.out)
