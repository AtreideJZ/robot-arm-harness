"""3.5.2 physical replay of three aligned arms, including within-command actuator writes."""
import argparse
import gzip
import json
from pathlib import Path

from audit_online import read, records
from audit_routes import digest
from camera import camera
from demo import HERE, write_json
from interrupt import ARMS, PRIMARY, rollout
from interrupt_trials import paired, sealed
from review_lower import Close
from review_routes import pack

TITLES = {
    "main":"末步持续松爪","timed":"已知时刻对照","locked":"指令被锁",
    "weak":"轻微松爪","pulse":"单步松爪","air":"末步单次松爪","clean":"正常下放"
}


def select(rows):
    seed=next(r["seed"] for r in rows if r["stratum"]=="natural")
    harmed=next((r["seed"] for r in rows if r["fixture"]=="weak_62" and
                 r["arms"]["keep"]["controlled"] and r["arms"]["stop"]["early_table"]),seed)
    return [
        ("main",seed,PRIMARY,ARMS),
        ("timed",seed,PRIMARY,("known_2","known_4","close")),
        ("locked",seed,PRIMARY,("keep","locked","close")),
        ("weak",harmed,"weak_62",ARMS),
        ("pulse",seed,"pulse_64",ARMS),
        ("air",seed,"pulse_66",ARMS),
        ("clean",seed,"clean",ARMS)]


def capture(protocol,source,grade,out):
    _,receipt=sealed(protocol,source)
    stats=read(grade/"verification.json")
    if (stats["raw_sha256"]!=receipt["raw_sha256"] or
            stats["cases_sha256"]!=digest(grade/"cases.jsonl")):
        raise ValueError("Detached grade")
    rows=list(map(json.loads,(grade/"cases.jsonl").read_bytes().splitlines()))
    choices=select(rows)
    selected={s for _,s,_,_ in choices}
    frames,panels,examples=[],{},{}
    for record in records(source/"raw.jsonl.gz"):
        x,active,groups=record["layout"],record["active"],record["groups"]
        seed=x["seed"]
        if seed not in selected:
            continue
        checks=paired(active,groups)
        info=dict(seed=seed,task="place",max_steps=80,goal=x["goal_xyz"],goal_xy_m=x["goal_xy"])
        with Close(info,[]) as scene:
            scene.closeup=camera(173,-10,.342,[*info["goal"][:2],.497])
            for kind,s,name,modes in choices:
                if seed!=s:
                    continue
                row=next(r for r in rows if r["seed"]==s and r["fixture"]==name)
                if checks[name]!=row["arms"]:
                    raise ValueError("Wrong grade")
                keys=[]
                for mode in modes:
                    key=f"{s}-{name}-{mode}"
                    keys.append(key)
                    if key in panels:
                        continue
                    trial=groups[name][mode]
                    prefix=panels.get(f"{s}-{name}-keep")
                    response=trial["response"]
                    through=response["tick"] if response and response["applied"] else 180
                    ids=[]
                    def shoot(tick):
                        if prefix and tick<=through:
                            ids.append(prefix["ids"][tick])
                        else:
                            ids.append(len(frames))
                            frames.append(scene.frame())
                    actual=rollout(scene.env,x,active,name,mode,shoot)
                    if actual!=trial or len(ids)!=181:
                        raise ValueError("Control or physics replay mismatch")
                    before=active["trace"][60]
                    ticks=trial["ticks"]
                    panels[key]=dict(mode=mode,ids=ids,score=checks[name][mode],
                        fingers=[before["fingers"]]+ticks["fingers"],
                        table=[before["table"]]+ticks["table"],
                        width=[sum(before["observation"][9:11])]+ticks["width"],
                        z=[before["block"][2]]+ticks["z"])
                examples[kind]=dict(kind=kind,title=TITLES[kind],seed=s,fixture=name,keys=keys)
                print(kind,seed,"frames",len(frames),flush=True)
        selected.remove(seed)
        if not selected:
            break
    ordered=[examples[k] for k,_,_,_ in choices]
    out.mkdir(parents=True,exist_ok=False)
    cache=out/"frames.json.gz"
    with gzip.open(cache,"wt",encoding="utf8",compresslevel=1) as stream:
        json.dump(dict(examples=ordered,panels=panels,frames=frames,stats=stats),stream,
                  ensure_ascii=False,allow_nan=False,separators=(",",":"))
    write_json(out/"verification.json",dict(choices=ordered,branches=len(panels),
        physics_ticks=180*len(panels),frames=len(frames),raw_sha256=stats["raw_sha256"],
        cases_sha256=stats["cases_sha256"],cache_sha256=digest(cache),script=digest(Path(__file__))))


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
        pack(args.pack,args.out,HERE/"interrupt.html.in")
