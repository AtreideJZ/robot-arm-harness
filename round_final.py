"""4.0 preserve the frozen final instances while updating the collector hash."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import write_json
from round_experiment import contract, sources


def main(frozen, out):
    design = read(frozen/"design.json")
    old = design["contract"]
    if digest(frozen/"design.json") != read(frozen/"receipt.json")["design_sha256"] \
            or old["split"] != "final" or design["sources"] != old["sources"] \
            or old != contract(old["split"], old["arm"], old["previous"], old["sources"]):
        raise ValueError("Frozen final evidence changed")
    revised = dict(design, contract=contract(old["split"], old["arm"], old["previous"]), sources=sources())
    assert revised["layouts"] == design["layouts"] and revised["excluded"] == design["excluded"]
    assert revised["fixtures"] == design["fixtures"] and revised["rule"] == design["rule"]
    assert revised["modes"] == design["modes"] and revised["model"] == design["model"]
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"design.json", revised)
    write_json(out/"receipt.json", dict(design_sha256=digest(out/"design.json"), instances=80,
                                        previous_design_sha256=digest(frozen/"design.json"),
                                        layouts_unchanged=True, exclusions_unchanged=True,
                                        reason="Collector accepts the frozen final layered baseline"))
    print("Final design resealed with identical instances", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    main(args.frozen, args.out)
