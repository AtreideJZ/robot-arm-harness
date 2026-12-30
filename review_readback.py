"""Synchronized, offline 2 ms replay with original Gate stops intact."""
import argparse
import gzip
import json
from pathlib import Path

from audit_online import records, read
from audit_routes import digest
from camera import camera
from readback_sim import assess, run
from readback_trials import frozen, checked
from demo import HERE, write_json
from review_lower import Close
from review_routes import pack


def capture(protocol,shadow,active,grade,out):
    layouts=frozen(protocol)
    receipts=[checked(shadow,protocol),checked(active,protocol,shadow)]
    stats=read(grade/"verification.json")
    if stats["receipts"]!=receipts or stats["cases_sha256"]!=digest(grade/"cases.jsonl"):
        raise ValueError("Detached grade")
    rows=[json.loads(r) for r in (grade/"cases.jsonl").read_bytes().splitlines()]
    seed=next(r["seed"] for r in rows if r["stratum"]=="natural" and r["fixture"]=="clean"
              and r["poll2"]["controlled"])
    x=next(a for a in layouts if a["seed"]==seed)
    groups={}
    for source in (shadow,active):
        groups.update(next(r["runs"] for r in records(source/"raw.jsonl.gz") if r["layout"]==x))
    selections={"early":["shadow","once","poll2"],"late2":["once","poll4","poll2"],
                "late4":["once","poll4","poll2"],"release":["shadow","once","poll2"],
                "clean":["poll2"],"slide":["once","poll2"],"shed":["once","poll2"]}
    unique={}
    info=dict(seed=seed,task="place",max_steps=80,goal=x["goal_xyz"],goal_xy_m=x["goal_xy"])
    panels,frames={},[]
    with Close(info,[]) as scene:
        scene.closeup=camera(173,-10,.342,[*x["goal_xyz"][:2],.497])
        for name,modes in selections.items():
            for mode in modes:
                trial=groups[mode][name]
                score=assess(trial,name)
                if score!=next(r[mode] for r in rows if r["seed"]==seed and r["fixture"]==name):
                    raise ValueError("Unmatched score")
                ids=[]
                def shoot(tick):
                    if tick!=len(ids):
                        raise ValueError("Non-contiguous tick")
                    bitmap=scene.frame()
                    if bitmap not in unique:
                        unique[bitmap]=len(frames)
                        frames.append(bitmap)
                    ids.append(unique[bitmap])
                actual=run(scene.env,x,name,mode,shoot)
                ticks=trial["ticks"]
                if actual!=trial or len(ids)!=len(ticks["fingers"])+1:
                    raise ValueError("Physics or decisions changed")
                start=trial["trace"][60]
                panels[name+"_"+mode]=dict(name=name,mode=mode,ids=ids,score=score,
                    commands=trial["events"][60:69],fingers=[start["fingers"]]+ticks["fingers"],
                    width=[sum(start["observation"][9:11])]+ticks["width"],
                    table=[start["table"]]+ticks["table"])
                print(name,mode,len(frames),flush=True)
    out.mkdir(parents=True,exist_ok=False)
    cache=out/"frames.json.gz"
    with gzip.open(cache,"wt",encoding="utf8",compresslevel=1) as stream:
        json.dump(dict(seed=seed,frames=frames,panels=panels,stats=stats["by_fixture"]),
                  stream,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    write_json(out/"verification.json",dict(seed=seed,branches=len(panels),
        frames=len(frames),physics_ticks=sum(len(p['ids'])-1 for p in panels.values()),
        cases_sha256=stats["cases_sha256"],cache_sha256=digest(cache),script=digest(Path(__file__))))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pack",type=Path)
    mode.add_argument("--capture",action="store_true")
    for key in ("protocol","shadow","active","grade","out"):
        cli.add_argument("--"+key,type=Path,required=key=="out")
    a=cli.parse_args()
    if a.pack:
        pack(a.pack,a.out,HERE/"readback.html.in")
    elif a.protocol and a.shadow and a.active and a.grade:
        capture(a.protocol,a.shadow,a.active,a.grade,a.out)
    else:
        cli.error("Capture needs --protocol --shadow --active --grade")
