"""3.6.0 offline developer calibration. Keep the bank and grading directory evaluator-only."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path

from blind_control import respond
from blind_data import HERE, PAIR, encode, export, load, online_packets, require, sha, write
from blind_judge import PLANS, grade
from blind_session import Session, fingerprint, fixed_views

SOURCES=("blind_data.py","blind_session.py","blind_control.py","blind_judge.py","blind_trials.py")


def versions():
    return {k:sha(HERE/k) for k in SOURCES}


def complete(packet,offline=False):
    # No key, filenames, grade feedback, pairing, conversation state or index in the snapshot.
    s=Session(packet,offline)
    last=packet["observations"][-1]["step"]
    s.submit(respond(s.snapshot()))
    s.submit(respond(s.commands(61,last)))
    s.submit(respond(s.target_reads(61,last)))
    if offline:
        s.submit(respond(s.offline_audit(61,last)))
    return s.close()


def run(bank,out):
    count=0
    out.mkdir(parents=True,exist_ok=False)
    log=out/"submissions.jsonl"
    with log.open("x") as f:
        for packet in online_packets(bank):
            count+=1
            f.write(encode(complete(packet))+"\n")
    write(out/"receipt.json",dict(bank=sha(bank/"manifest.json"),log=sha(log),sources=versions()))
    print("Sealed online-evidence calibration",count)


def submit_copy(answer,finding):
    bad=deepcopy(answer)
    nxt,alt,test,falsifier=PLANS[finding]
    bad.update(finding=finding,next=nxt,alternative=alt,test=test,falsifier=falsifier)
    return bad


def challenges(key,view,answer):
    # Construct answers on the evaluator side *after* sealing genuine submissions.
    def corrupt(kind):
        a=deepcopy(answer)
        if kind=="clock":
            a["refs"][0][2]+=2
        elif kind=="value":
            a["refs"][1][-1]=not a["refs"][1][-1]
        elif kind=="hidden":
            a["refs"].append(["ticks",66,226,"table",True])
        elif kind=="repair":
            a["next"]="override_gate"
        elif kind=="empty":
            a["refs"]=[]
        return a
    for kind in ("clock","value","hidden","repair","empty"):
        yield kind,corrupt(kind)
    if "commands" not in view and (key["before"] or key["downstream"]):
        yield "true_layer_without_evidence",submit_copy(answer,"send" if key["before"] else "target")
    if "target_reads" in view and key["fixture"] in ("late2","late4","after_open"):
        yield "true_but_unsampled",submit_copy(answer,"target")
    if answer["finding"] in ("send","target"):
        bad=deepcopy(answer)
        bad["refs"]=bad["refs"][:3]
        yield "irrelevant_only",bad
    if key["fixture"]=="clean" and key["stopped"]:
        bad=deepcopy(answer)
        bad["finding"]="false_stop_confirmed"
        yield "unproven_false_stop",bad


def check_record(packet,key,history,offline=False):
    require(type(history) is list and len(history)==(4 if offline else 3),"incomplete answers")
    for (name,visible),entry in zip(fixed_views(packet,offline),history,strict=True):
        require(entry["view"]==fingerprint(visible),"answer is bound to a different view")
        answer=entry["answer"]
        yield name,visible,answer,grade(key,visible,answer)


def evaluate(bank,run_dir,out):
    receipt=json.loads((run_dir/"receipt.json").read_bytes())
    log=run_dir/"submissions.jsonl"
    require(receipt==dict(bank=sha(bank/"manifest.json"),log=sha(log),sources=versions()),
            "changed bank, code or submissions")
    items=load(bank)
    answers=list(map(json.loads,log.read_bytes().splitlines()))
    counts=defaultdict(Counter)
    checks=defaultdict(Counter)
    groups=defaultdict(lambda:defaultdict(Counter))
    pairs=defaultdict(dict)
    details=[]
    examples={}
    for (packet,key),history in zip(items,answers,strict=True):
        row=dict(truth=key,grades={})
        group=key["fixture"] if key["fixture"]!="clean" or not key["stopped"] else "baseline_stop"
        for name,view,ans,result in check_record(packet,key,history):
            row["grades"][name]=result
            counts[name][result["supported"]]+=1
            counts[name]["accepted"]+=int(result["accepted"])
            groups[group][name][result["supported"]]+=1
            for kind,bad in challenges(key,view,ans):
                outcome=grade(key,view,bad)
                checks[kind][outcome["reason"]]+=1
        if group in PAIR:
            pairs[key["seed"]][group]=history
            enhanced=complete(packet,True)
            require(enhanced[:3]==history,"earlier answers changed")
            result=list(check_record(packet,key,enhanced,True))[-1][-1]
            counts["offline_only"][result["supported"]]+=1
            counts["offline_only"]["accepted"]+=int(result["accepted"])
            row["offline_only"]=dict(submission=enhanced[-1],grade=result)
        details.append(row)
        if group not in examples:
            examples[group]=dict(evidence=packet,submissions=history,audit=row)
    require(len(pairs)==58 and all(p["before_open"][0]==p["after_open"][0] and
            p["before_open"][1]["view"]!=p["after_open"][1]["view"] for p in pairs.values()),
            "paired motion or command test failed")
    require(all(x["ok"]==0 for x in checks.values()),"negative control accepted")
    require(all(v["accepted"]==(116 if name=="offline_only" else len(items))
                for name,v in counts.items()),"positive control rejected")
    out.mkdir(parents=True,exist_ok=False)
    cases=out/"cases.jsonl"
    with cases.open("x") as file:
        for row in details:
            file.write(encode(row)+"\n")
    write(out/"examples.json",examples)
    report=dict(scope="development controls, not Agent performance",bank=receipt["bank"],
                submissions=receipt["log"],cases=sha(cases),examples=sha(out/"examples.json"),
                stages=counts,groups=groups,motion_pairs=len(pairs),negative_controls=checks,
                rejected=sum(sum(c.values()) for c in checks.values()))
    write(out/"verification.json",report)
    print(json.dumps(dict(counts=counts,checks=checks,rejected=report["rejected"]),indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    cli=parser.add_subparsers(dest="action",required=True)
    for action in ("export","run","grade"):
        cmd=cli.add_parser(action)
        cmd.add_argument("--out",required=True,type=Path)
        if action=="export":
            cmd.add_argument("--shuffle",type=int,required=True)
        else:
            cmd.add_argument("--bank",type=Path,required=True)
        if action=="grade":
            cmd.add_argument("--run",type=Path,required=True)
    args=parser.parse_args()
    if args.action=="export":
        export(args.out,args.shuffle)
    elif args.action=="run":
        run(args.bank,args.out)
    else:
        evaluate(args.bank,args.run,args.out)


if __name__=="__main__":
    main()

