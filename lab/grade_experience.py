"""Audit adoption from public features to physical actions. Keep development outcomes out of fitting."""
import argparse
from collections import Counter
import json
from math import dist
from pathlib import Path
from statistics import mean, median

from audit_online import read, records, compare_run
from audit_planner import verify_dispatch
from audit_routes import digest
from demo import HERE, write_json, write_jsonl
from experience_data import frozen
from harness.experience import HINTS, load_memory
from learn_routes import outcome, pair_evidence

ARMS = ("empty", "neutral", "candidate", "greedy")


def grade_case(row, memories):
    layout = row["layout"]
    baseline = row["empty"]
    trace = baseline["trace"]
    a,b = (p[:2] for _,p in baseline["result"]["route"]["checkpoints"])
    start,goal = trace[21]["observation"][3:5], trace[21]["goal"][:2]
    sa,sb = dist(start,a),dist(start,b)
    ab,ba = sa+dist(a,b)+dist(b,goal), sb+dist(a,b)+dist(a,goal)
    order = "BA" if ba < ab-1e-9 else "AB"
    nearest = "BA" if sb < sa-1e-9 else "AB"
    first,other = (sa,sb) if order=="AB" else (sb,sa)
    threshold = memories["candidate"].threshold_mm
    match = (layout["task"]=="place" and first*1000 >= threshold
             and first-other >= .04 and abs(ab-ba) <= .015)
    record = dict(seed=layout["seed"], stratum=layout["stratum"], task=layout["task"],
                  first_m=first, detour_m=abs(ab-ba), eligible=match)
    for mode in ARMS:
        r = row[mode]
        events = r["planning"]
        verify_dispatch(r, events)
        e = events[1]
        inject = mode in HINTS and match
        expected = nearest if mode=="greedy" or (mode=="candidate" and match) else order
        if (r["trace"][:22] != trace[:22] or r["actions"][:21] != baseline["actions"][:21]
                or e["candidates"] != ["CarryTo(A)", "CarryTo(B)"] or e["first_executed_step"] != 22
                or e["proposal"]["estimates_m"] != ([sa,sb] if mode=="greedy" else [ab,ba])
                or e["decision"]["target"] != expected[0] or e["proposal"]["target"] != expected[0]
                or r["result"]["route"]["order"] != expected or r["actions"][21]["target_id"] != expected[0]):
            raise AssertionError("Unexpected prefix, candidate calculation, proposal or execution")
        for i, event in enumerate(events):
            ctx = event["context"]
            should_hint = i==1 and inject
            refs = [memories[mode].memory_id] if should_hint else []
            if (ctx["memory_refs"] != refs or ctx.get("hint") != (HINTS[mode] if should_hint else None)
                    or event.get("retrieval", {}).get("injected", False) != should_hint
                    or event["rejection"] or event["revision_requested"] or event["fallback"]
                    or event["proposal"]["request_id"] != ctx["request_id"]
                    or ctx["check"] != r["checks"][ctx["state"]["obs"]["step"]]["monitor"]):
                raise AssertionError("Unexpected injection, permission or evidence")
            if mode != "greedy" and event["memory_version"] != memories[mode].memory_id:
                raise AssertionError("Unexpected memory version")
        for i, target in enumerate([*expected, "goal"]):
            segment = r["actions"][21+13*i:34+13*i]
            if (len(segment)!=13 or not events[i+1]["arrival"]["confirmed"]
                    or events[i+1]["arrival"]["target"] != target
                    or any(act["target_id"] != target or act["applied_action"] != r["trace"][act["step"]]["action"]
                           for act in segment)):
                raise AssertionError("Invalid physical visits")
        if expected == order:
            compare_run(r, baseline)
        elif mode == "candidate":
            compare_run(r, row["greedy"])
        diff = next((i for i,(x,y) in enumerate(zip(baseline["actions"],r["actions"]),1)
                     if x["applied_action"] != y["applied_action"]), None)
        if diff != (22 if expected!=order else None):
            raise AssertionError("Action change does not agree with the chosen route")
        record[mode] = dict(**outcome(r), first_difference=diff, memory_refs=e["context"]["memory_refs"],
                            hint=e["context"].get("hint"), requests=len(events),
                            request_ms=sum(ev["elapsed_ms"] for ev in events))
    # Match wire length and all visible fields except the opaque ID, hint and request ID.
    def visible(arm):
        ctx = dict(row[arm]["planning"][1]["context"], request_id=None)
        return json.dumps(ctx, sort_keys=True)
    neutral, real = map(visible, ("neutral","candidate"))
    if match:
        neutral = neutral.replace(memories["neutral"].memory_id, memories["candidate"].memory_id)
        if len(neutral) != len(real) or neutral.replace(HINTS["neutral"], HINTS["candidate"]) != real:
            raise AssertionError("Unmatched control context")
    elif not neutral == real == visible("empty"):
        raise AssertionError("No-match context changed")
    return record


def costs(rows, left, right):
    both = [r for r in rows if r[left]["success"] and r[right]["success"]]
    if not both:
        return dict(n=0)
    delta = [r[right]["carry_xy_m"]-r[left]["carry_xy_m"] for r in both]
    return dict(n=len(both), left=left, right=right, mean_delta_m=mean(delta), median_delta_m=median(delta),
                longer=sum(d>0 for d in delta), shorter=sum(d<0 for d in delta),
                **{k:dict(mean_m=mean(r[k]["carry_xy_m"] for r in both),
                          steps=sum(r[k]["steps"] for r in both)) for k in (left,right)})


def summary(rows):
    matches = [r for r in rows if r["eligible"]]
    state = Counter(("both_pass" if c else "harm") if b else ("rescued" if c else "both_fail")
                    for b,c in ((r["empty"]["success"],r["candidate"]["success"]) for r in rows))
    return dict(layouts=len(rows), hits=len(matches), changed=sum(r["candidate"]["first_difference"]==22
                for r in rows), transitions=state, success={m:sum(r[m]["success"] for r in rows) for m in ARMS},
                free_vs_candidate=costs(rows,"empty","candidate"),
                changed_cost=costs(matches,"empty","candidate"),
                greedy_vs_candidate=costs(rows,"greedy","candidate"))


def grade(protocol, train, candidate, dev, out):
    splits, card = frozen(protocol), read(candidate/"candidate.json")
    manifest, receipt = read(dev/"manifest.json"), read(dev/"receipt.json")
    memories = {k:load_memory(candidate,k) for k in ARMS[:3]}
    if (digest(dev/"raw.jsonl.gz") != receipt["raw_sha256"]
            or digest(dev/"manifest.json") != receipt["manifest_sha256"]
            or digest(HERE/"run_experience.py") != manifest["collector_sha256"]
            or digest(HERE/"learn_routes.py") != card["extractor_sha256"]
            or digest(candidate/"candidate.json") != manifest["candidate_sha256"]
            or digest(protocol/"protocol.json") != manifest["protocol_sha256"]
            or manifest["protocol_sha256"] != card["source"]["protocol_sha256"]
            or digest(train/"raw.jsonl.gz") != card["source"]["raw_sha256"]
            or manifest["layouts"] != splits["dev"]):
        raise ValueError("Mismatched versions or splits")
    starts = set()
    ledger = map(json.loads,(candidate/"evidence.jsonl").read_bytes().splitlines())
    for i,(layout, pair, line) in enumerate(zip(splits["train"], records(train/"raw.jsonl.gz"), ledger,
                                              strict=True),1):
        observed = pair_evidence(layout,pair["free"],pair["alternative"],i)
        if (pair["layout"] != layout or observed != {k:v for k,v in line.items() if k!="matched"}
                or observed["start_id"] in starts):
            raise ValueError("Evidence does not reproduce from the training pair")
        starts.add(observed["start_id"])
    cases = []
    for layout, row in zip(splits["dev"], records(dev/"raw.jsonl.gz"), strict=True):
        if layout != row["layout"] or layout["start_id"] in starts:
            raise ValueError("Duplicate or mismatched development input")
        starts.add(layout["start_id"])
        cases.append(grade_case(row, memories))
    groups = {k:summary([r for r in cases if r["stratum"]==k]) for k in sorted({r["stratum"] for r in cases})}
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out/"cases.jsonl",cases)
    total = summary(cases)
    write_json(out/"verification.json", dict(**receipt, train_pairs=len(splits["train"]),
            independent_starts=len(starts), selected=card["selection"], total=total, strata=groups,
            requests={k:sum(r[k]["requests"] for r in cases) for k in ARMS},
            saved_seeds=[r["seed"] for r in cases if not r["empty"]["success"] and r["candidate"]["success"]],
            failed_seeds=[r["seed"] for r in cases if not r["candidate"]["success"]],
            candidate_id=card["id"], promoted=False, cases_sha256=digest(out/"cases.jsonl"),
            grader_sha256=digest(Path(__file__))))
    print(total)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("protocol","train","candidate","dev","out"):
        p.add_argument("--"+flag,type=Path,required=True)
    grade(**vars(p.parse_args()))
