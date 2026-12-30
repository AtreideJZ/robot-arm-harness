"""Independent transcript replay. Judgments use only returned rows, coverage uses all legal rows."""
import argparse
from collections import Counter
import json
from pathlib import Path

from blind_data import encode, load, require, sha, write
from blind_judge import allowed, grade, verify_refs
from blind_session import fingerprint
from query_lab import BANK, BUDGET, MODES, OLD, TOOLS, contract

LOCATIONS = ("send", "target")


def replay(packet, key, mode, events):
    public = {"observations": packet["observations"]}
    if mode == "given":
        public.update({name: packet[name] for name in TOOLS})
    end = public["observations"][-1]["step"]
    require(type(events) is list and 1 <= len(events) <= BUDGET + 1, "bad budget")
    stages = []
    for pos, event in enumerate(events):
        final = pos == len(events) - 1
        fields = {"view", "answer", "request", "reason"}
        require(set(event) == (fields if final else fields | {"returned"}), "invalid event")
        require(event["view"] == fingerprint(public), "view mismatch")
        answer = event["answer"]
        result = grade(key, public, answer)
        refs = verify_refs(public, answer["refs"])
        require(isinstance(refs, set) and refs, "invalid or absent citation")
        stages.append(dict(**result, references=len(refs), finding=answer["finding"]))
        request = event["request"]
        if final:
            require(request is None, "no final submission")
            continue
        require(mode in ("fixed", "adaptive", "reads_first"), "unexpected query")
        require(type(request) is dict and set(request) == {"tool", "first", "last"}, "wrong request")
        name, a, b = (request[k] for k in ("tool", "first", "last"))
        require(name in TOOLS and name not in public and type(a) is type(b) is int
                and 61 <= a <= b <= end, "illegal request")
        # Rebuild from archived rows, not the respondent's copy.
        rows = packet[name][a-61:b-60]
        require([r["step"] for r in rows] == list(range(a, b + 1)) and
                encode(rows) == encode(event["returned"]), "wrong response")
        public[name] = rows
    expected = allowed(key, {k: packet[k] for k in ("observations", *TOOLS)})[1]
    match = result["accepted"] and answer["finding"] == expected
    return dict(stages=stages, expected=expected, match=match, calls=len(events)-1,
                rows=sum(len(e["returned"]) for e in events[:-1]),
                overclaim=answer["finding"] in LOCATIONS and not match,
                repair=answer["next"] not in ("none", "compare", "commands", "target_reads", "more_evidence")
                       or answer["test"] not in ("leave_unchanged", "toggle_send_check",
                                                 "toggle_readback", "replay_with_dense_reads"))


def summarize(entries):
    scores = [v for v, _ in entries]
    def count(expected):
        return sum(s["match"] and s["expected"] == expected for s in scores)
    calls = sum(s["calls"] for s in scores)
    return dict(calls=calls, mean_calls=calls/len(scores), returned_rows=sum(s["rows"] for s in scores),
                histogram=Counter(s["calls"] for s in scores),
                tools=Counter(e["request"]["tool"] for _, h in entries for e in h[:-1]),
                stops=Counter(h[-1]["reason"] for _, h in entries),
                paths=Counter(">".join(t["finding"] for t in s["stages"]) for s in scores),
                correct_by_group={f: count(f) for f in (*LOCATIONS, "unknown", "no_signal")},
                located=sum(count(f) for f in LOCATIONS),
                full_match=sum(s["match"] for s in scores),
                final_supported=sum(s["stages"][-1]["accepted"] for s in scores),
                overclaims=sum(s["overclaim"] for s in scores),
                unresolved_claims=sum(s["expected"]=="unknown" and s["overclaim"] for s in scores),
                normal_wrong_location=sum(s["expected"]=="no_signal" and s["overclaim"] for s in scores),
                repairs=sum(s["repair"] for s in scores),
                valid_references=sum(r["references"] for s in scores for r in s["stages"]),
                decisions=sum(len(s["stages"]) for s in scores),
                rejected_decisions=sum(not r["accepted"] for s in scores for r in s["stages"]))


def evaluate(run, out):
    design, log = run/"design.json", run/"episodes.jsonl"
    receipt = json.loads((run/"receipt.json").read_bytes())
    require(receipt == dict(design=sha(design), log=sha(log)) and
            json.loads(design.read_bytes()) == contract(), "changed run or code")
    old = OLD/"submissions.jsonl"
    require(sha(old) == json.loads((OLD/"receipt.json").read_bytes())["log"], "old submissions changed")
    records = {m: [] for m in MODES}
    rows, same_inputs = [], {}
    for (packet, key), line, previous in zip(load(BANK), log.read_bytes().splitlines(),
                                              old.read_bytes().splitlines(), strict=True):
        histories = json.loads(line)
        require(set(histories) == set(MODES), "missing mode")
        fixed = [{k:e[k] for k in ("answer","view")} for e in histories["fixed"]]
        require(encode(fixed) == encode(json.loads(previous)), "old fixed run differs")
        require([e["request"]["tool"] for e in histories["fixed"][:-1]] == list(TOOLS),
                "fixed order changed")
        row = {}
        for mode, events in histories.items():
            for event in events:
                tag = (mode, event["view"])
                response = fingerprint({k:event[k] for k in ("answer","reason","request")})
                require(same_inputs.setdefault(tag, response) == response, "same view, different decision")
            score = replay(packet, key, mode, events)
            records[mode].append((score, events))
            row[mode] = score
        rows.append(row)
    metrics = {m:summarize(v) for m,v in records.items()}
    fixed, agent = metrics["fixed"], metrics["adaptive"]
    lost = sum(r["fixed"]["match"] and not r["adaptive"]["match"] for r in rows)
    mismatches = sum(a[-1]["answer"]["finding"] != b[-1]["answer"]["finding"]
                     for (_, a), (_, b) in zip(records["adaptive"], records["fixed"], strict=True))
    passed = (not lost and not mismatches and agent["full_match"] == len(rows)
              and not agent["rejected_decisions"] and not agent["repairs"]
              and agent["calls"] < fixed["calls"])
    out.mkdir(parents=True, exist_ok=False)
    cases = out/"cases.jsonl"
    with cases.open("x") as f:
        for row in rows:
            f.write(encode(row)+"\n")
    report = dict(scope="historical development, rule policies", inputs=receipt, cases=sha(cases),
                  questions=len(rows), groups=Counter(r["fixed"]["expected"] for r in rows),
                  metrics=metrics, original_fixed_equal=len(rows), inconsistent_decisions=0,
                  lost=lost, finding_differences=mismatches, saved=fixed["calls"]-agent["calls"],
                  additional_if_reads_first=metrics["reads_first"]["calls"]-agent["calls"],
                  passed=passed)
    write(out/"verification.json", report)
    print({m:(v["calls"],v["located"],v["full_match"]) for m,v in metrics.items()})
    print("Pass:", passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    evaluate(args.run, args.out)
