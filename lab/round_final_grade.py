"""4.0 grade the completed final physical archive against layered at both phases."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from blind_data import encode
from demo import write_json
from round_experiment import evaluate, sources
from round_policy import summarize


def main(source):
    design = read(source/"design.json")
    if design["contract"]["split"] != "final" or (source/"verification.json").exists():
        raise ValueError("Final is already graded or its implementation changed")
    previous = digest(source/"receipt.json")
    for number in range(3):
        receipt = read(source/f"wave{number}-receipt.json")
        if receipt["plan"] != digest(source/f"wave{number}.json") \
                or receipt["raw"] != digest(source/f"wave{number}.jsonl.gz"):
            raise ValueError("Changed final physical archive")
        if number == 0 and read(source/"receipt.json")["design_sha256"] != digest(source/"design.json"):
            raise ValueError("Final design chain broken")
        previous = digest(source/f"wave{number}-receipt.json")
    first = read(source/"first.json")
    second = read(source/"second.json")
    if first["previous"] != digest(source/"wave0-receipt.json") \
            or second["previous"] != digest(source/"wave1-receipt.json"):
        raise ValueError("Final decision chain broken")
    rows = list(evaluate(second["rows"], design, source, 2))
    serialized = "".join(encode(row)+"\n" for row in rows)
    if (source/"cases.jsonl").exists():
        if (source/"cases.jsonl").read_text(encoding="utf-8") != serialized:
            raise ValueError("Recomputed final cases differ")
    else:
        (source/"cases.jsonl").write_text(serialized, encoding="utf-8")
    report = dict(schema="fetch-two-round-batch-grade-v1", design=digest(source/"design.json"),
                  previous=digest(source/"wave2-receipt.json"), cases=digest(source/"cases.jsonl"),
                  sources=design["sources"], split="final", arm="targeted", skipped=first["skipped"],
                  baseline="layered", grader=digest(Path(__file__)),
                  metrics=summarize(rows, design["modes"], {0:"layered", 38:"layered"}))
    write_json(source/"verification.json", report)
    print("Final graded against layered", len(rows), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    main(parser.parse_args().source)
