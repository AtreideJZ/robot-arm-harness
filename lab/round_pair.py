"""4.0 pair budget-v2 arms on identical starts and freeze a fresh final."""
import argparse
from pathlib import Path

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json
import round_experiment as base
from round_budget import PRIOR, contract_v2, make_design


def main(source, out):
    targeted = read(source/"r2-targeted/design.json")
    out.mkdir(parents=True, exist_ok=False)
    (out/"r2-targeted").mkdir()
    write_json(out/"r2-targeted/design.json", targeted)
    write_json(out/"r2-targeted/receipt.json", dict(design_sha256=digest(out/"r2-targeted/design.json"),
                                                   instances=80, per_arm_budget=240))
    layouts = base.assignment("r2", "random", targeted["layouts"], targeted["rule"])
    design = dict(targeted, created=base.datetime.now().astimezone().isoformat(),
                  contract=contract_v2("r2", "random", targeted["contract"]["previous"]),
                  layouts=layouts, sources=base.sources())
    assert [x["start_id"] for x in layouts] == [x["start_id"] for x in targeted["layouts"]]
    assert all(x["name"] == y["name"] for x, y in zip(layouts, targeted["layouts"]) if x["name"] == "clean")
    (out/"r2-random").mkdir()
    write_json(out/"r2-random/design.json", design)
    write_json(out/"r2-random/receipt.json", dict(design_sha256=digest(out/"r2-random/design.json"),
                                                 instances=80, per_arm_budget=240))
    previous = [path.relative_to(HERE) for path in PRIOR]
    previous += [(out/"r2-targeted").relative_to(HERE), (out/"r2-random").relative_to(HERE),
                 source.joinpath("r2-random").resolve().relative_to(HERE)]
    final = make_design("final", "targeted", previous)
    (out/"final").mkdir()
    write_json(out/"final/design.json", final)
    write_json(out/"final/receipt.json", dict(design_sha256=digest(out/"final/design.json"),
                                              instances=80, per_arm_budget=240))
    print("Paired arms and independent final frozen", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base.RANGES.update(r2=(11_500_000, 11_700_000), final=(11_700_000, 11_900_000))
    main(args.source, args.out)
