"""Offline labels and first-alarm timing for the frozen 3.5.1 speed comparison."""
import argparse
from collections import Counter
from pathlib import Path
from statistics import median

from audit_online import read, records
from audit_routes import digest
from cadence import INTERVALS, MODES, encode, observe, verify_baseline
from cadence_trials import inputs
from demo import write_json, write_jsonl
from grade_holdout import physical, public
from grade_lower import validate_branch
from lower_trials import fixtures
from route_versions import verified


def classify(event, truth, start):
    """Cut off at the first touch or first dual recontact, never extrapolate past release."""
    tick = event["tick"] if event else None
    detach, back, table = (truth[k] for k in ("detach_tick","recontact_tick","table_tick"))
    headroom = delay = None
    if truth["label"] == "secure":
        status = "false_stop" if event else "pass"
    elif truth["label"] != "loss":
        status = "unscored"
    elif not event:
        status = "miss"
    elif start and tick <= (start-61)*20:
        status = "prior"
    elif tick < detach:
        status = "precursor"
    elif table and tick >= table:
        status = "late_table"
    elif back and tick >= back:
        status = "after_recontact"
    else:
        status = "timely"
        headroom = 2*(min(back or 120,table or 120)-tick)
        delay = 2*(tick-detach)
    return dict(status=status, alarm_ms=tick*2 if event else None,
                reason=event["reason"] if event else None, delay_ms=delay,
                remaining_ms=headroom, positive=bool(headroom and headroom>0))


def case(x, active, f, b, clean):
    row = validate_branch(x,active,f,b,clean)
    data = b["dense"]
    stream = data["stream"]
    events = observe(public(active["trace"][21]),stream)
    if data["alarms"] != events:
        raise ValueError("Changed dense alarm")
    verify_baseline(events,b["shadow"])
    for i in range(6):
        if stream[4*i+3] != encode(20*(i+1),public(b["trace"][i])):
            raise ValueError("Mismatched public sample at command boundary")
    prefix = 4*((f["start"] or 67)-61)
    if (stream[:prefix] != clean["dense"]["stream"][:prefix] or
            any(b["ticks"][k][:prefix*5] != clean["ticks"][k][:prefix*5] for k in ("fingers","table"))):
        raise ValueError("Divergent prefix before intervention")
    result = {k:row[k] for k in ("seed","stratum","order","fixture","kind","start","truth")}
    result["readings"] = {m:{str(ms):classify(events[str(ms)][m],row["truth"],f["start"])
                             for ms in INTERVALS} for m in MODES}
    return result


def common(row):
    return row["truth"]["label"]=="loss" and all(
        v["status"]!="prior" for by_ms in row["readings"].values() for v in by_ms.values())


def summary(rows):
    out = dict(n=len(rows),starts=len({r["seed"] for r in rows}),
               labels=Counter(r["truth"]["label"] for r in rows),
               detail=Counter(r["truth"]["detail"] for r in rows))
    for mode in MODES:
        out[mode] = {}
        for interval in INTERVALS:
            items = [r["readings"][mode][str(interval)] for r in rows]
            counts = Counter(i["status"] for i in items)
            room = [i["remaining_ms"] for i in items if i["status"]=="timely"]
            delay = [i["delay_ms"] for i in items if i["status"]=="timely"]
            pairs = [(r["readings"][mode]["40"],i) for r,i in zip(rows,items,strict=True)
                     if r["truth"]["label"]=="loss"]
            def stat(a):
                return [min(a),median(a),max(a)] if a else None
            gains = [r["seed"] for r,i in zip(rows,items,strict=True)
                     if i["positive"] and not r["readings"][mode]["40"]["positive"]]
            out[mode][str(interval)] = dict(counts=counts,
                false_stop_starts=len({r["seed"] for r,i in zip(rows,items,strict=True)
                                       if i["status"]=="false_stop"}),
                positive=sum(v>0 for v in room), at_least_ms={
                    str(d):sum(v>=d for v in room) for d in (10,20,40)},
                remaining_min_median_max_ms=stat(room), delay_min_median_max_ms=stat(delay),
                positive_gains_vs_40=len(gains), gain_starts=len(set(gains)),
                positive_losses_vs_40=sum(a["positive"] and not b["positive"] for a,b in pairs),
                paired_shift_ms=stat([a["alarm_ms"]-b["alarm_ms"] for a,b in pairs
                                      if a["positive"] and b["positive"]]))
    return out


def sealed(protocol,source):
    layouts = inputs(protocol)
    manifest = verified(source/"manifest.json")
    receipt = read(source/"receipt.json")
    if (manifest["layouts"] != layouts or manifest["fixtures"] != fixtures()
            or manifest["protocol_sha256"] != digest(protocol/"protocol.json")
            or receipt["manifest_sha256"] != digest(source/"manifest.json")
            or receipt["raw_sha256"] != digest(source/"raw.jsonl.gz")
            or receipt["active"] != len(layouts)):
        raise ValueError("Detached data or changed protocol")
    return layouts,receipt


def grade(protocol,source,out):
    layouts,receipt = sealed(protocol,source)
    rows, skipped = [], []
    successes = 0
    for x,record in zip(layouts,records(source/"raw.jsonl.gz"),strict=True):
        active, branches = record["active"],record["branches"]
        if x != record["layout"]:
            raise ValueError("Changed layout")
        physical(x,active)
        successes += active["result"]["success"]
        if not branches and len(active["trace"]) <= 61:
            skipped.append(x["seed"])
            continue
        if list(branches) != [f["name"] for f in fixtures()]:
            raise ValueError("Incomplete diagnostic matrix")
        for f in fixtures():
            rows.append(case(x,active,f,branches[f["name"]],branches["clean"]))
    if receipt["branches"] != len(rows):
        raise ValueError("Changed branch count")
    def by(key):
        return {k:summary([r for r in rows if r[key]==k]) for k in sorted({r[key] for r in rows})}
    out.mkdir(parents=True,exist_ok=False)
    write_jsonl(out/"cases.jsonl",rows)
    data = dict(**receipt,active_success=successes,pre_lower_exclusions=skipped,
                boundaries=len(rows)*75,ticks=len(rows)*120,dense_samples=len(rows)*24,
                matching_40ms_observers=len(rows)*len(MODES),overall=summary(rows),
                common=summary([r for r in rows if common(r)]),
                by_fixture=by("fixture"),by_kind=by("kind"),
                by_detail={k:summary([r for r in rows if r["truth"]["detail"]==k])
                           for k in sorted({r["truth"]["detail"] for r in rows})},
                cases_sha256=digest(out/"cases.jsonl"),decision="shadow_only")
    write_json(out/"verification.json",data)
    print("Verified",len(rows),"branches",data["overall"]["labels"],"common",data["common"]["n"])


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ("protocol","source","out"):
        cli.add_argument("--"+name,type=Path,required=True)
    grade(**vars(cli.parse_args()))
