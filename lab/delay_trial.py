"""Blind two-query comparison on paired views. No grades are returned during a run."""
import argparse
import json
from pathlib import Path
import random

from blind_data import HERE, archive, encode, project, require, sha, write
from delay_policy import MODES, solve


def verify(batch):
    receipt=json.loads((batch/"receipt.json").read_bytes())
    design=json.loads((batch/"design.json").read_bytes())
    require(receipt["raw"]==sha(batch/"raw.jsonl.gz") and receipt["design"]==sha(batch/"design.json"),
            "unverified collection")
    for name,h in design["sources"].items():
        require(h==sha(HERE/name), "frozen code changed: "+name)
    require(design["phases"]==[0,38] and design["budget"]==2 and
            design["windows"]==[1,3,"all"], "wrong design")
    return design


def visible(t,phase):
    # The old projector is a strict whitelist. Supply only the write-time sample there.
    require(phase in (0,38), "bad phase")
    events=[dict(e,reads=e["reads"][:1]) for e in t["events"]]
    packet=project(dict(t,events=events))
    for window in packet["target_reads"]:
        e=t["events"][window["step"]-1]
        require([r["ms"] for r in e["reads"]]==[0,38], "missing physical sample")
        read=e["reads"][int(phase==38)]
        window["samples"]=[dict(ms=window["ms"]+phase,target=list(read["observed"]))]
    return packet


def cases(batch):
    design=verify(batch)
    tasks=[]
    skipped=[]
    for layout,entry in zip(design["layouts"],archive(batch/"raw.jsonl.gz"),strict=True):
        require(layout==entry["layout"] and set(entry["runs"])==set(design["fixtures"]), "wrong case")
        clean=entry["runs"]["clean"]
        for name,t in entry["runs"].items():
            if len(t["events"])<design["fixtures"][name].get("step",0):
                require(t==clean, "changed before injection")
                skipped.append([layout["seed"],name])
                continue
            for phase in design["phases"]:
                tasks.append((layout,name,t,clean,phase))
    random.Random(362).shuffle(tasks)
    return tasks,skipped


def run(batch,out):
    tasks,skipped=cases(batch)
    out.mkdir(parents=True,exist_ok=False)
    log=out/"submissions.jsonl"
    with log.open("x") as f:
        for _,_,t,_,phase in tasks:
            packet=visible(t,phase)
            f.write(encode({m:solve(packet,m) for m in MODES})+"\n")
    write(out/"receipt.json",dict(batch=sha(batch/"receipt.json"), submissions=sha(log),
        sources={n:sha(HERE/n) for n in ("delay_policy.py","delay_trial.py","delay_grade.py")},
        views=len(tasks),excluded=skipped))
    print("Submitted",len(tasks),"views; unexposed branches",len(skipped))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    run(**vars(p.parse_args()))
