"""3.6.0 evaluator-side export. Only observations are released initially."""
import gzip
import json
import random
from collections import Counter
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SETS = {
    "3": ("v2-shadow", "v2-enforce", ("clean", "before_open", "after_open", "before_release")),
    "4": ("shadow", "active", ("clean", "early", "late2", "late4", "release", "slide", "shed")),
}
PAIR = ("before_open", "after_open")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def sha(path):
    with path.open("rb") as file:
        h = sha256()
        for chunk in iter(lambda: file.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write(path, item):
    with path.open("x", encoding="utf8") as file:
        json.dump(item, file, indent=2, allow_nan=False)
        file.write("\n")


def archive(path):
    with gzip.open(path) as stream:
        for line in stream:
            yield json.loads(line)


def vector(values, length):
    require(len(values)==length and all(type(v) in (int,float) for v in values), "invalid vector")
    return list(values)


def project(t):
    """Allowlist only. Relative milliseconds from the end of step 60."""
    obs, commands, reads = [], [], []
    last = min(len(t["events"]),67)
    require(last>=61, "no lowering")
    for i in [21,*range(60,last+1)]:
        row, check = t["trace"][i], t["checks"][i]
        require(row["step"]==i==check["env_step"] and type(check["gate"]["allow"]) is bool,
                "misaligned observation")
        require(row["stage"] in ("lift","carry","lower","release"), "invalid phase")
        obs.append(dict(step=i, ms=(i-60)*40, stage=row["stage"], allow=check["gate"]["allow"],
                        grip=vector(row["grip"],3), block=vector(row["block"],3),
                        joints=vector(row["observation"][9:11],2), goal=vector(row["goal"],3)))
        if i<=60:
            continue
        e=t["events"][i-1]
        start=(i-61)*40
        require(e["step"]==i and e["stage"]==row["stage"] and e["sent"]==row["action"],
                "misaligned command")
        commands.append(dict(step=i,ms=start,stage=row["stage"],
                             contract=-1 if row["stage"]=="lower" else 1,
                             skill=vector(e["expected"],4),buffer=vector(e["presented"],4),
                             sent=vector(e["sent"],4)))
        # Missing is different from a matching read. Never substitute latched/applied.
        samples=e.get("reads",[])
        require([r["ms"] for r in samples] in ([],[0]),"unexpected shadow read schedule")
        reads.append(dict(step=i,ms=start,end_ms=start+40,
                          samples=[dict(ms=start+r["ms"],target=vector(r["observed"],2))
                                   for r in samples]))
    return dict(observations=obs,commands=commands,target_reads=reads)


def enhanced(t):
    return [dict(step=i,ms=(i-61)*40,written=vector(e["driver"],2),held=vector(e["latched"],2))
            for i,e in enumerate(t["events"][60:67],61)]


def discrepancy(t):
    # Private answer facts come from physical application, not from the policy under test.
    before, downstream = [], []
    for e in t["events"][60:67]:
        if e["expected"]!=e["presented"] or e["presented"]!=e["sent"]:
            before.append(e["step"])
        if any(v!=e["driver"] for v in e.get("applied",[e["latched"]])):
            downstream.append(e["step"])
    return before,downstream


def check_pairs(items):
    pairs={}
    for packet,key in items:
        if key["fixture"] in PAIR:
            pairs.setdefault(key["seed"],{})[key["fixture"]]=packet
    for group in pairs.values():
        a,b=(group[k] for k in PAIR)
        require(encode(a["observations"])==encode(b["observations"]), "pair leaked motion")
        require(a["commands"][:-1]==b["commands"][:-1] and
                a["commands"][-1]["sent"][3]==1 and b["commands"][-1]["sent"][3]==-1,
                "lost command distinction")
        require(a["target_reads"]==b["target_reads"] and
                all(not x["samples"] for x in a["target_reads"]), "invented target read")
    return len(pairs)


def extract():
    known=json.loads((RESULTS/"phase3-5-retro/summary.json").read_bytes())["sha256"]
    inputs, items, excluded, skipped = {}, [], Counter(), Counter()
    starts=set()
    for stage,(shadow,active,selection) in SETS.items():
        def source(name):
            path=RESULTS/("phase3-5-"+stage+"-"+name)
            rel=path.relative_to(RESULTS).as_posix()
            inputs[rel]=sha(path)
            require(inputs[rel]==known[rel],"changed source "+rel)
            return path
        fixtures=json.loads(source(("v2-" if stage=="3" else "")+"design/rules.json").read_bytes())["contract"]["fixtures"]
        cases={(r["seed"],r["fixture"]):r for r in map(json.loads,source("grade/cases.jsonl").read_bytes().splitlines())}
        left,right=[archive(source(folder+"/raw.jsonl.gz")) for folder in (shadow,active)]
        for a,b in zip(left,right,strict=True):
            layout=a["layout"]
            require(layout==b["layout"] and layout["start_id"] not in starts,"layout mismatch")
            starts.add(layout["start_id"])
            seed=layout["seed"]
            groups=({"shadow":a["runs"],"enforce":b["runs"]} if stage=="3"
                    else {**a["runs"],**b["runs"]})
            for mode,group in groups.items():
                require(set(group)==set(fixtures),"incomplete controls")
                for name,t in group.items():
                    f=fixtures[name]
                    step=f.get("step",0)
                    score=cases[seed,name][mode]
                    reached=len(t["events"])>=step
                    require(score["reached"]==reached and score["steps"]==len(t["events"]),"bad exposure")
                    if not reached:
                        require(t==group["clean"],"unexpected difference before injection")
                        excluded[stage]+=1
                        continue
                    if mode!="shadow" or name not in selection:
                        skipped[stage]+=1
                        continue
                    packet=project(t)
                    before,after=discrepancy(t)
                    require(before==([step] if "before" in f else []) and
                            after==([step] if "actuator" in f or "value" in f else []),
                            "event not confirmed by raw records")
                    if name in PAIR:
                        packet["audit_targets"]=enhanced(t)
                    key=dict(source=stage,seed=seed,fixture=name,before=before,downstream=after,
                             first_read_changed=bool(after and f.get("at_ms")==0),
                             stopped=t["end"]=="gate_blocked", exposure_step=step,
                             loss=score["loss"],touch=score["touch"],success=score["success"],
                             controlled=score["controlled"])
                    items.append((packet,key))
    require(len(starts)==128 and excluded=={"3":48,"4":240},"wrong source split")
    require(len(items)==626 and check_pairs(items)==58,"wrong calibration set")
    return items,dict(inputs=inputs,starts=len(starts),unexposed=dict(excluded),
                     other_branches=dict(skipped),pairs=58,questions=len(items))


def export(out, shuffle):
    items,meta=extract()
    random.Random(shuffle).shuffle(items)
    out.mkdir(parents=True,exist_ok=False)
    (out/"private").mkdir()
    files=("motion.jsonl","private/evidence.jsonl","private/key.jsonl")
    with (out/files[0]).open("x") as motion,(out/files[1]).open("x") as evidence,(out/files[2]).open("x") as keys:
        for p,k in items:
            motion.write(encode({"observations":p["observations"]})+"\n")
            evidence.write(encode(p)+"\n")
            keys.write(encode(k)+"\n")
    write(out/"manifest.json",dict(meta,shuffle=shuffle,scope="development calibration only",
                                   files={name:sha(out/name) for name in files}))
    print("Exported",len(items),"questions. Excluded",meta["unexposed"])


def online_packets(bank):
    """Serve only the fixed observation, command and sampled read layers, without loading labels."""
    meta=json.loads((bank/"manifest.json").read_bytes())
    motion,evidence=bank/"motion.jsonl",bank/"private/evidence.jsonl"
    for name in ("motion.jsonl","private/evidence.jsonl"):
        require(meta["files"][name]==sha(bank/name),"changed evidence")
    count=0
    with motion.open() as obs, evidence.open() as stream:
        for m,v in zip(obs,stream,strict=True):
            packet=json.loads(v)
            require(json.loads(m)=={"observations":packet["observations"]},"wrong motion")
            count+=1
            yield {k:packet[k] for k in ("observations","commands","target_reads")}
    require(count==meta["questions"],"wrong batch size")


def load(bank):
    meta=json.loads((bank/"manifest.json").read_bytes())
    files=("motion.jsonl","private/evidence.jsonl","private/key.jsonl")
    for name in files:
        require(meta["files"][name]==sha(bank/name),"changed bank")
    rows=[]
    with (bank/files[0]).open() as motion,(bank/files[1]).open() as evidence,(bank/files[2]).open() as keys:
        for m,e,k in zip(motion,evidence,keys,strict=True):
            packet=json.loads(e)
            require(json.loads(m)=={"observations":packet["observations"]},"wrong motion")
            rows.append((packet,json.loads(k)))
    require(len(rows)==meta["questions"] and check_pairs(rows)==58,"incomplete bank")
    return rows

