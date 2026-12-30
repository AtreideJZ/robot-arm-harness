"""Read a paired 2.4 archive and export one row per completed Pick, without rerunning Fetch."""
import argparse
import csv
import gzip
import json
from pathlib import Path


def attempts(record, case_line):
    case = record["case"]
    for side in ("a", "b"):
        run = record[side]
        result = run["result"]
        for decision in run["decisions"]:
            if decision["completed_skill"] != "Pick" or decision["active_skill"] is not None:
                continue
            step = decision["env_step"]
            row = run["checks"][step]
            # A retry starts attempt 2 on the same observation that ended attempt 1.
            proof = row.get("retry_source", row["monitor"])
            if (proof["step"], proof["attempt_id"], proof["stage"]) != (
                    step, decision["attempt_id"], "lift"):
                raise ValueError(f"Mismatched lift in case {case_line}, side {side}")
            following = run["actions"][step:step+1]
            if (following[0]["step"] if following else None) != row["executed_step"]:
                raise ValueError(f"Mismatched next action in case {case_line}, side {side}")
            yield dict(case_line=case_line, side=side, task=case["task"], seed=case["seed"],
                       mode=case["mode"], budget=case["budget"], miss=case["miss"], pulse=case["pulse"],
                       attempt=proof["attempt_id"], lift_step=step, remaining=decision["remaining_steps"],
                       hand_rise_m=proof["hand_rise_m"], block_rise_m=proof["block_rise_m"],
                       verdict=proof["verdict"], decision=decision["reason"],
                       next_step=row["executed_step"], next_stage=following[0]["stage"] if following else None,
                       end_reason=result["end_reason"], total_steps=result["steps"],
                       episode_success=result["success"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="New CSV file")
    args = parser.parse_args()
    with gzip.open(args.sweep / "raw.jsonl.gz", "rt", encoding="utf-8") as archive:
        rows = [row for i, line in enumerate(archive, 1) for row in attempts(json.loads(line), i)]
    if not rows:
        parser.error("No completed Pick in archive")
    with args.out.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} attempts -> {args.out}")


if __name__ == "__main__":
    main()
