"""Freeze a reset-only, two-direction holdout, then collect every arm before grading."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from math import dist
from pathlib import Path

import gymnasium as gym
import arm
from audit_online import read, records
from audit_routes import digest
from demo import HERE, write_json
from experience_data import A, B, online
from harness.experience import fingerprint, identifier, load_memory
from route_versions import RULE, evaluate, seal, verified
from run_experience import greedy

PRIOR = HERE/"results"
CANDIDATE = PRIOR/"phase3-3-candidate"
DEV = PRIOR/"phase3-3-grade"
N = dict(natural_place=32, natural_hold=32, AB_long=24, AB_adjacent=12, BA_long=24, BA_adjacent=12)
FIRST, LIMIT = 500000, 1000000
XS = (1.28,1.29,1.30,1.31,1.32,1.33)
MARGINS = (.002,.006,.010,.014)
PROBES_PER_GROUP = 2
ARMS = ("empty","neutral","candidate","greedy")
PROBE_ARMS = ("empty","candidate")


def previous():
    """Compare start positions, not just seed labels. No holdout outcome enters screening."""
    prior = PRIOR/"phase3-2-3-runs"
    old = prior/"raw.jsonl.gz"
    frozen = PRIOR/"phase3-3-design/protocol.json"
    card = read(CANDIDATE/"candidate.json")
    if (digest(old) != read(prior/"receipt.json")["raw_sha256"]
            or digest(frozen) != card["source"]["protocol_sha256"]):
        raise ValueError("Changed historical inputs")
    seen = {identifier(r["runs"]["unchanged"]["trace"][0]["block"][:2]) for r in records(old)}
    seen.update(x["start_id"] for batch in read(frozen)["splits"].values() for x in batch)
    if len(seen) != 196:
        raise ValueError("Unexpected historical overlap")
    return seen


def development():
    check = read(DEV/"verification.json")
    cases = DEV/"cases.jsonl"
    if (digest(cases) != check["cases_sha256"] or check["candidate_id"] != read(CANDIDATE/"candidate.json")["id"]
            or digest(CANDIDATE/"candidate.json") != read(PRIOR/"phase3-3-dev/manifest.json")["candidate_sha256"]):
        raise ValueError("Development version mismatch")
    rows = list(map(json.loads,cases.read_bytes().splitlines()))
    if len(rows) != check["layouts"]:
        raise ValueError("Incomplete development screening")
    # The auxiliary nearest-point comparator becomes a formal release criterion on unseen layouts.
    return evaluate(rows, final=False)


def contract():
    files = ("demo.py","audit_routes.py","audit_online.py","audit_intervention.py","audit_planner.py",
             "experience_data.py","run_experience.py","learn_routes.py","grade_experience.py",
             "grade_revision.py","route_versions.py","holdout_routes.py","grade_holdout.py")
    meta = dict(schema="paired-holdout-v1", runtime=fingerprint(), rules=RULE,
                seed_range=[FIRST,LIMIT], groups=N, free=list(ARMS), probe=list(PROBE_ARMS),
                per_group_both_precedence_constraints=PROBES_PER_GROUP, custom_goal_x=list(XS),
                reset_margin_m=list(MARGINS), min_first_saving_m=.04,
                long_m=.30, adjacent_m=.27, natural_min_travel_m=.10, directed_min_travel_m=.11,
                sample="First eligible resets. No result screening, omissions, substitutions or retries.",
                group="First letter of AB/BA is farther but has a shorter full route at reset.",
                metric="Primary: all free cases paired. Cost: XY block steps 21-60, joint successes only.",
                ancillary="First two of each stratum with A-last and B-last. Never pooled with free cases.",
                followup="Reconstruct distinct stopped lowerings offline after grading. No score changes.",
                candidate_sha256=digest(CANDIDATE/"candidate.json"), dev_sha256=digest(DEV/"cases.jsonl"),
                candidate_memory=load_memory(CANDIDATE).memory_id, dev=development(),
                files={f:digest(HERE/f) for f in files})
    return meta


def endpoint(start, order, index):
    """Solve d(goal,far)-d(goal,near) = first-leg penalty + reset margin."""
    far,near = (A,B) if order=="AB" else (B,A)
    x = XS[index%len(XS)]
    margin = MARGINS[(index//len(XS))%len(MARGINS)]
    need = dist(start,far)-dist(start,near)+margin
    lo,hi = .601,.898
    for _ in range(42):
        y = (lo+hi)/2
        residual = dist((x,y),far)-dist((x,y),near)-need
        if (residual < 0) == (order=="AB"):
            lo = y
        else:
            hi = y
    goal = [x,(lo+hi)/2]
    if abs(dist(goal,far)-dist(goal,near)-need)>1e-8 or dist(start,goal)<.11:
        return None
    return goal


def sample(excluded):
    counts, layouts = Counter(), []
    seen = set(excluded)
    with gym.make(arm.ENV_ID,render_mode=None) as env:
        for seed in range(FIRST,LIMIT):
            obs,_ = env.reset(seed=seed)
            s,g = obs["achieved_goal"],obs["desired_goal"]
            dz = g[2]-s[2]
            task = "place" if abs(dz)<=.001 else "hold" if .10<=dz<=.23 else None
            if task is None:
                continue
            start = s[:2].tolist()
            band,goal = "natural_"+task,None
            if counts[band]>=N[band] or dist(start,g[:2])<.10:
                da,db = dist(start,A),dist(start,B)
                far = max(da,db)
                if task!="place" or far<.27 or abs(da-db)<.04:
                    continue
                order = "AB" if da>db else "BA"
                band = order+("_long" if far>=.30 else "_adjacent")
                if counts[band]>=N[band]:
                    continue
                goal = endpoint(start,order,counts[band])
                if goal is None:
                    continue
            key = identifier(start)
            if key in seen:
                continue
            seen.add(key)
            counts[band]+=1
            layouts.append(dict(seed=seed, task=task, stratum=band, reset_xy=start, start_id=key,
                                goal_xy=goal, goal_xyz=[*(goal or g[:2].tolist()),float(g[2])],
                                probe=counts[band]<=PROBES_PER_GROUP))
            if counts==N:
                return layouts
    raise ValueError(f"Insufficient reset geometry, do not substitute groups: {counts}")


def freeze(out):
    meta = contract()
    starts = previous()
    out.mkdir(parents=True, exist_ok=False)
    seal(out/"rules.json",dict(created=datetime.now().astimezone().isoformat(),contract=meta,
                               historical_id=identifier(sorted(starts))))
    layouts = sample(starts)
    seal(out/"protocol.json",dict(created=datetime.now().astimezone().isoformat(),layouts=layouts,
                                   rules_sha256=digest(out/"rules.json")))
    print("Frozen before any action",Counter(x["stratum"] for x in layouts),layouts[-1]["seed"])


def frozen(folder):
    rules, protocol = verified(folder/"rules.json"),verified(folder/"protocol.json")
    layouts = protocol["layouts"]
    starts = previous()
    ids = {x["start_id"] for x in layouts}
    counts = Counter()
    if (protocol["rules_sha256"]!=digest(folder/"rules.json") or rules["contract"]!=contract()
            or identifier(sorted(starts))!=rules["historical_id"] or starts&ids or len(ids)!=len(layouts)
            or len({x["seed"] for x in layouts})!=len(layouts)):
        raise ValueError("Holdout contract or split changed")
    for x in layouts:
        counts[x["stratum"]]+=1
        if (x["start_id"]!=identifier(x["reset_xy"]) or not FIRST<=x["seed"]<LIMIT
                or x["probe"]!=(counts[x["stratum"]]<=PROBES_PER_GROUP)):
            raise ValueError("Wrong group or intervention")
    if counts!=N:
        raise ValueError("Incomplete groups")
    return layouts


def collect(protocol,out):
    layouts = frozen(protocol)
    banks = {k:load_memory(CANDIDATE,k) for k in ARMS[:-1]}
    out.mkdir(parents=True,exist_ok=False)
    manifest = out/"manifest.json"
    seal(manifest,dict(created=datetime.now().astimezone().isoformat(),layouts=layouts,
                       protocol_sha256=digest(protocol/"protocol.json"),primary=list(ARMS[:3]),
                       auxiliary="greedy",release_comparators=["empty","neutral","greedy"]))
    raw = out/"raw.jsonl.gz"
    probes = 0
    with gzip.open(raw,"xt",encoding="utf8",compresslevel=1) as f:
        for i,x in enumerate(layouts,1):
            free = {k:online(x,v) for k,v in banks.items()}
            free["greedy"] = greedy(x)
            hard = {}
            if x["probe"]:
                for last in "AB":
                    hard[last]={k:online(x,banks[k],last) for k in PROBE_ARMS}
                    probes+=len(PROBE_ARMS)
            f.write(json.dumps(dict(layout=x,**free,hard=hard),allow_nan=False)+"\n")
            if i%16==0:
                print(i,"layouts recorded",flush=True)
    write_json(out/"receipt.json", dict(manifest_sha256=digest(manifest),raw_sha256=digest(raw),
               layouts=len(layouts), free_runs=len(ARMS)*len(layouts), hard_runs=probes))


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze",action="store_true")
    mode.add_argument("--collect",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args = cli.parse_args()
    if args.freeze:
        freeze(args.out)
    else:
        collect(args.collect,args.out)
