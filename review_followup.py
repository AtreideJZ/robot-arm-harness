"""Attach separately labeled simulation branches to a read-only 3.4 replay cache."""
import argparse
import gzip
import json
from math import dist
from pathlib import Path

import arm
from audit_online import read, records
from audit_routes import digest
from camera import SAMPLES
from demo import write_json
from review_revision import RevisionScene


def attach(cache, diagnostic, out):
    source,log = cache/"frames.json.gz",diagnostic/"diagnostic.jsonl.gz"
    meta,audit = read(cache/"selection.json"),read(cache/"verification.json")
    notes = read(diagnostic/"verification.json")
    if (digest(cache/"summary.json")!=meta["summary_sha256"]
            or digest(cache/"verification.json")!=meta["verification_sha256"]
            or digest(source)!=audit["cache_sha256"] or digest(log)!=notes["diagnostic_sha256"]
            or meta["full_raw_sha256"]!=notes["source_sha256"]):
        raise ValueError("Unmatched caches")
    with gzip.open(source,"rt",encoding="utf8") as f:
        data = json.load(f)
    frames = data["frames"]
    items = {e["layout"]["seed"]:e for e in data["examples"]}
    observations = 0
    for run in records(log):
        s = run["summary"]
        e = items[s["seed"]]
        order, stop = s["order"],s["blocked_after"]
        if e["branches"]["empty"]["steps"]!=stop or e["branches"]["empty"]["success"]:
            raise ValueError("Not the original blocked trajectory")
        rows = []
        with RevisionScene(run["result"],run["trace"]) as scene:
            for row,sub in scene.play():
                if sub not in (0,SAMPLES):
                    continue
                i = row["step"]
                if (i!=len(rows) or arm.contacts(scene.raw)!={k:row[k] for k in ("table","fingers")}
                        or (i and row["action"]!=run["actions"][i-1]["applied_action"])):
                    raise ValueError("Diagnostic replay mismatch")
                if i<=stop:
                    earlier=e["motion"][order][i]
                    if earlier["block"]!=row["block"][:2] or earlier["stage"]!=row["stage"]:
                        raise ValueError("Prefix mismatch")
                    index = earlier["frame"]
                else:
                    index = len(frames)
                    frames.append(scene.frame())
                rows.append(dict(frame=index,stage=row["stage"],fingers=row["fingers"],
                                 error_m=dist(row["block"],row["goal"]),table=row["table"]))
                observations+=1
        e["diagnostic"]=dict(summary=s,rows=rows)
    if sum("diagnostic" in e for e in data["examples"])!=notes["distinct_stops"]:
        raise ValueError("Missing follow-up")
    out.mkdir(parents=True,exist_ok=False)
    archive = out/"frames.json.gz"
    with gzip.open(archive,"wt",encoding="utf8",compresslevel=1) as f:
        json.dump(data,f,separators=(",",":"),allow_nan=False)
    write_json(out/"summary.json",dict(**read(cache/"summary.json"),diagnostic=notes))
    write_json(out/"verification.json",dict(audit,cache_sha256=digest(archive),frames=len(frames),
               extra_observations=observations,diagnostics=notes["distinct_stops"],
               original_cache_sha256=digest(source),extra_frames=len(frames)-audit["frames"]))
    write_json(out/"selection.json",dict(meta,summary_sha256=digest(out/"summary.json"),
               verification_sha256=digest(out/"verification.json"),diagnostic_sha256=digest(log),
               followup_sha256=digest(Path(__file__))))


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("cache","diagnostic","out"):
        cli.add_argument("--"+k,type=Path,required=True)
    attach(**vars(cli.parse_args()))
