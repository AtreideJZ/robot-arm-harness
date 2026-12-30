"""Render selected 3.5.1 traces and public readings in the offline timing viewer."""
import argparse
import gzip
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from cadence import samples
from demo import HERE, write_json
from grade_cadence import case, sealed
from grade_holdout import public
from lower_shadow import components
from lower_trials import fixtures
from review_lower import render
from review_routes import pack


def select(rows):
    # Examples are descriptive; aggregate tables always use every graded branch.
    result=[]
    def add(title, predicate):
        row=next((r for r in rows if predicate(r)),None)
        if row:
            key=(row["seed"],row["fixture"])
            if key not in [t[1] for t in result]:
                result.append((title,key,row))
    def candidate(r,ms):
        return r["readings"]["axes_grip"][ms]
    def loss(r):
        return r["truth"]["label"]=="loss"
    add("末步松爪",lambda r:r["fixture"]=="open_66" and r["stratum"]=="natural")
    add("正常下放",lambda r:r["kind"]=="clean" and r["readings"]["current"]["40"]["status"]=="false_stop")
    add("横向扰动",lambda r:r["kind"]=="lateral" and r["readings"]["current"]["10"]["status"]=="false_stop")
    add("短暂脱离",lambda r:r["fixture"]=="weak_62" and loss(r) and r["truth"]["recontact_tick"])
    add("单步松爪",lambda r:r["fixture"]=="pulse_64" and loss(r))
    add("末步轻微松爪",lambda r:r["fixture"]=="weak_66" and loss(r) and not candidate(r,"10")["positive"])
    add("仅 10 ms 留有时间",lambda r:loss(r) and candidate(r,"10")["positive"]
        and not candidate(r,"20")["positive"])
    add("提前报警",lambda r:loss(r) and candidate(r,"10")["status"]=="precursor")
    add("更快仍有代价",lambda r:loss(r) and candidate(r,"20")["positive"] and not candidate(r,"10")["positive"])
    return result


def capture(protocol,source,grade,out):
    _,receipt=sealed(protocol,source)
    stats=read(grade/"verification.json")
    if (stats["raw_sha256"]!=receipt["raw_sha256"] or
            stats["cases_sha256"]!=digest(grade/"cases.jsonl")):
        raise ValueError("Detached grade")
    rows=list(map(json.loads,(grade/"cases.jsonl").read_bytes().splitlines()))
    selected=select(rows)
    frames,examples=[],{}
    by_name={f["name"]:f for f in fixtures()}
    for record in records(source/"raw.jsonl.gz"):
        x,active=record["layout"],record["active"]
        for title,key,r in selected:
            seed,name=key
            if x["seed"]!=seed:
                continue
            b=record["branches"][name]
            f=by_name[name]
            if case(x,active,f,b,record["branches"]["clean"])!=r:
                raise ValueError("Different case")
            indices=render(active,b,f,frames,None)
            anchor=public(active["trace"][21])
            start=public(active["trace"][60])
            if active["trace"][60]["fingers"]!=2 or active["trace"][60]["table"]:
                raise ValueError("Changed starting contacts")
            series=[components(anchor,start)]+[components(anchor,o) for _,o in
                                               samples(anchor,b["dense"]["stream"],10)]
            examples[key]=dict(title=title,row=r,indices=indices,ticks=b["ticks"],series=series)
            print(title,seed,name,len(frames),flush=True)
        if len(examples)==len(selected):
            break
    ordered=[examples[k] for _,k,_ in selected]
    if not ordered:
        raise ValueError("Missing examples")
    out.mkdir(parents=True,exist_ok=False)
    cache=out/"frames.json.gz"
    with gzip.open(cache,"wt",encoding="utf8",compresslevel=1) as log:
        json.dump(dict(examples=ordered,frames=frames,stats=stats),log,allow_nan=False,
                  ensure_ascii=False,separators=(",",":"))
    write_json(out/"verification.json",dict(cases=[list(k) for _,k,_ in selected],
               physics_ticks=120*len(ordered),frames=len(frames),observations=len(ordered)*67,
               raw_sha256=stats["raw_sha256"],cases_sha256=stats["cases_sha256"],
               cache_sha256=digest(cache),script=digest(Path(__file__))))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture",type=Path)
    mode.add_argument("--pack",type=Path)
    cli.add_argument("--grade",type=Path)
    cli.add_argument("--protocol",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if args.capture:
        if not args.protocol or not args.grade:
            cli.error("Capture needs matching protocol and grade")
        capture(args.protocol,args.capture,args.grade,args.out)
    else:
        pack(args.pack,args.out,HERE/"cadence.html.in")
