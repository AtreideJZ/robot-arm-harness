"""4.0 release the actual selected candidate after both curriculum gates."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import write_json


def authorize(comparisons, final):
    from round_protocol import check_card, evidence
    root = comparisons[0].parent
    if (comparisons != [root/"r1-comparison", root/"r2-comparison"]
            or final != root/"final" or not (root/"manifest.json").is_file()):
        raise ValueError("Require distinct rounds 1, 2 and a bound 4.0.1 final split")
    for n in (1, 2):
        check_card(root, n)
    return evidence(root, "final")[0]


def release(comparisons, final, out):
    cards = [read(path/"comparison.json") for path in comparisons]
    passed = len(cards) == 2 and all(card["passed"] for card in cards)
    grade = authorize(comparisons, final) if final and passed else None
    candidate, accepted = None, False
    if grade:
        candidate = read(final/"design.json")["rule"]["candidate"]
        gains = [grade["metrics"][candidate][str(phase)]["gained"] for phase in (0, 38)]
        losses = sum(grade["metrics"][candidate][str(phase)]["lost"] +
                     grade["metrics"][candidate][str(phase)]["original_lost"] for phase in (0, 38))
        accepted = all(gain > 0 for gain in gains) and losses == 0
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"assessment.json", dict(schema="fetch-two-round-release-v1",
               action=f"accept_{candidate}_opt_in" if accepted else "keep_original",
               accepted=accepted, candidate=candidate, final_runs=80+grade["metrics"][candidate]["0"]["trials"] if grade else 0,
               costs=grade["costs"] if grade else None,
               comparisons=[dict(round=card["round"], passed=card["passed"],
                                 targeted_gains=card["targeted"]["gained"],
                                 random_gains=card["random"]["gained"]) for card in cards],
               final=grade["metrics"] if grade else None,
               evidence=dict(comparisons=[digest(path/"comparison.json") for path in comparisons],
                             final=digest(final/"verification.json") if grade else None),
               note="Opt-in research candidate only; default controller and 3.9 axes_2mm decision unchanged"))
    print("Release", accepted, candidate, "final original+selected", 80+grade["metrics"][candidate]["0"]["trials"] if grade else 0, flush=True)


def verify(root):
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as tmp:
        out = Path(tmp)/"decision"
        release([root/"r1-comparison", root/"r2-comparison"], root/"final", out)
        if read(out/"assessment.json") != read(root/"release"/"assessment.json"):
            raise ValueError("Decision mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--r1-comparison", type=Path, required=True)
    parser.add_argument("--r2-comparison", type=Path, required=True)
    parser.add_argument("--final", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    release([args.r1_comparison, args.r2_comparison], args.final, args.out)
