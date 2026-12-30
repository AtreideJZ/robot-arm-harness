"""3.4 offline viewer. Show all failures plus the first all-success case in each group."""
import argparse
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_online import read, records
from audit_routes import digest
from demo import HERE, write_json
from holdout_routes import N, ARMS
from review_experience import capture
from review_routes import pack
from route_versions import resolve


def render(source, release, out):
    resolve(release)
    receipt = read(source/"receipt.json")
    raw,manifest = source/"raw.jsonl.gz",source/"manifest.json"
    if (digest(raw)!=receipt["raw_sha256"] or digest(manifest)!=receipt["manifest_sha256"]
            or digest(raw)!=read(release/"assessment.json")["evidence"]["raw"]):
        raise ValueError("Inconsistent archive")
    selected, examples = [], set()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with gzip.open(folder/"raw.jsonl.gz","xt",encoding="utf8") as f:
            for x,r in zip(read(manifest)["layouts"],records(raw),strict=True):
                if x!=r["layout"]:
                    raise ValueError("Unpaired example")
                if all(r[k]["result"]["success"] for k in ARMS):
                    if x["stratum"] in examples:
                        continue
                    examples.add(x["stratum"])
                selected.append(x)
                f.write(json.dumps({k:r[k] for k in ("layout",*ARMS)},allow_nan=False)+"\n")
        write_json(folder/"manifest.json",dict(layouts=selected,primary=list(ARMS[:3]),auxiliary="greedy"))
        write_json(folder/"receipt.json",dict(raw_sha256=digest(folder/"raw.jsonl.gz"),
                                               manifest_sha256=digest(folder/"manifest.json")))
        capture(folder,out)
    audit = read(release/"verification.json")
    cases = [dict(seed=c["seed"], group=c["stratum"], eligible=c["eligible"],
                  first_m=c["first_m"], detour_m=c["detour_m"],
                  **{k: {j:c[k][j] for j in ("order","success","steps","carry_xy_m","stop")} for k in ARMS})
             for c in map(json.loads,(release/"cases.jsonl").read_bytes().splitlines())]
    summary = dict(release=read(release/"release.json"),assessment=read(release/"assessment.json"),
                   audit=audit, cases=cases, groups=list(N), selected=[x["seed"] for x in selected])
    write_json(out/"summary.json",summary)
    write_json(out/"selection.json",dict(summary_sha256=digest(out/"summary.json"),
               verification_sha256=digest(out/"verification.json"), full_raw_sha256=digest(raw),
               capture_sha256=digest(HERE/"review_experience.py"),review_sha256=digest(Path(__file__))))


def build(cache,out):
    meta = read(cache/"selection.json")
    if (meta["summary_sha256"]!=digest(cache/"summary.json")
            or meta["verification_sha256"]!=digest(cache/"verification.json")):
        raise ValueError("Edited review")
    path = HERE/"holdout.html.in"
    with TemporaryDirectory() as tmp:
        template = Path(tmp)/"report.html.in"
        data = (cache/"summary.json").read_text(encoding="utf8").replace("<",r"\u003c")
        template.write_text(path.read_text(encoding="utf8").replace("@SUMMARY@",data),encoding="utf8")
        pack(cache,out,template)
    write_json(out/"sources.json",dict(**meta,template=digest(path)))


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture",type=Path)
    mode.add_argument("--pack",type=Path)
    cli.add_argument("--release",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args = cli.parse_args()
    if args.capture:
        if not args.release:
            cli.error("--capture requires --release")
        render(args.capture,args.release,args.out)
    else:
        build(args.pack,args.out)
