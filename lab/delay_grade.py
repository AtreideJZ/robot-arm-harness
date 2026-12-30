"""3.6.2 evaluator. Locate an observed inconsistency, without inferring a unique physical cause."""
import argparse
from collections import Counter
import json
from pathlib import Path

from blind_data import HERE, encode, require, sha, write
from blind_judge import FIELDS, PLANS, verify_refs
from blind_session import fingerprint
from delay_trial import cases, visible, verify
from delay_policy import MODES


def physical(t,fixture,phase):
    """Check the injection against the actual command and every integrated actuator target."""
    events,trace=t["events"],t["trace"]
    step=fixture.get("step")
    require(len(events)+1==len(trace)==len(t["checks"]) and
            len(t["ticks"])==20*(min(len(events),67)-60), "missing observations")
    if t["end"]=="gate_blocked":
        require(len(events)<=66 and not t["checks"][-1]["gate"]["allow"], "wrong cutoff")
    send,wrong,sampled=[],[],[]
    for e in events[60:67]:
        i=e["step"]
        require(trace[i]["action"]==e["sent"]==e["presented"] and
                t["checks"][i-1]["executed_step"]==i and t["checks"][i-1]["gate"]["allow"]
                and e["expected"][:3]==e["sent"][:3] and not e["restored"], "wrong dispatch")
        if e["expected"]!=e["sent"]:
            send.append(i)
            require(abs(e["sent"][3]-fixture["before"])<1e-7, "wrong command value")
        driver=[q+e["sent"][3] for q in trace[i-1]["observation"][9:11][::-1]]
        require(driver==e["driver"] and len(e["applied"])==20, "bad driver")
        wrong.extend([i,j*2] for j,x in enumerate(e["applied"]) if x!=driver)
        for r in e["reads"]:
            # Positive-time change follows read. At zero the change precedes it.
            idx=max(0,r["ms"]//2-1)
            require(r["observed"]==e["applied"][idx], "invented sample")
            if r["ms"]==phase and r["observed"]!=driver:
                sampled.append(i)
    require(send==([step] if "before" in fixture else []), "send exposure mismatch")
    require(wrong==([[step,j] for j in range(fixture["at"],40,2)] if "at" in fixture else []),
            "target exposure mismatch")
    require(sampled==([step] if "at" in fixture and (fixture["at"]==0 or phase>fixture["at"]) else []),
            "timing mismatch")
    for n,tick in enumerate(t["ticks"]):
        require(tick[0]==n+1 and tick[3]==(fixture.get("friction",1) if n//20+61==step else 1),
                "surface mismatch")
    return ("send",step) if send else ("target",step) if sampled else (None,None)


def judge(view,answer,truth):
    """Check finding, exact step, local proof, symptom and bounded suggestion at this turn."""
    require(set(answer)==FIELDS|{"at_step"}, "bad schema")
    refs=verify_refs(view,answer["refs"])
    require(isinstance(refs,set), "bad reference")
    prev,end=view["observations"][-2:]
    symptom="gate_stop" if not end["allow"] else (
        "opened" if sum(end["joints"])-sum(prev["joints"])>=.015 else "opening_delayed")
    require(answer["symptom"]==symptom, "wrong symptom")
    needed={("observations",end["step"],end["ms"],f) for f in ("stage","allow","joints")}
    if end["stage"]=="release":
        needed.add(("observations",prev["step"],prev["ms"],"joints"))
    layer,step=truth
    cmds={r["step"]:r for r in view.get("commands",[])}
    reads={r["step"]:r for r in view.get("target_reads",[])}
    supported=step in cmds and (layer=="send" or step in reads)
    expected=layer if supported else ("no_signal" if symptom=="opened" else "unknown")
    require(answer["finding"]==expected and
            encode(answer["at_step"])==encode(step if supported else None), "unsupported layer or step")
    for i in ({end["step"],step} if supported else {end["step"]}):
        if i in cmds:
            needed.update(("commands",i,cmds[i]["ms"],k) for k in ("skill","buffer","sent","contract"))
        if i in reads:
            r=reads[i]
            needed.add(("observations",i-1,r["ms"],"joints"))
            needed.update(("target_reads",i,x["ms"],"target") for x in r["samples"])
            if i==end["step"]:
                needed.update(("target_reads",i,r["ms"],k) for k in ("sample_count","end_ms"))
    require(needed<=refs,"missing witness")
    if supported:
        cmd=cmds[step]
        if layer=="send":
            require(cmd["skill"][3]==cmd["contract"]!=cmd["sent"][3],"missing command conflict")
        else:
            joints=next(o["joints"] for o in view["observations"] if o["step"]==step-1)
            target=[q+cmd["sent"][3] for q in joints[::-1]]
            require(any(x["target"]!=target for x in reads[step]["samples"]), "missing target conflict")
    nxt,alt,test,falsifier=PLANS[expected]
    if expected=="unknown":
        nxt=next((k for k in ("commands","target_reads") if k not in view),nxt)
    require((answer["next"],answer["alternative"],answer["test"],answer["falsifier"])==
            (nxt,alt,test,falsifier), "bad recommendation")
    return len(refs)


def replay(packet,mode,history,truth):
    v={"observations":packet["observations"]}
    end=v["observations"][-1]["step"]
    require(1<=len(history)<=3,"bad budget")
    count=rows=0
    for j,e in enumerate(history):
        require(e["view"]==fingerprint(v),"wrong view")
        count+=judge(v,e["answer"],truth)
        if j==len(history)-1:
            require(e["request"] is None and "returned" not in e,"not sealed")
        else:
            name=("commands","target_reads")[j]
            first={"last":end,"three":max(61,end-2),"all":61,"audit":61}[mode]
            require(e["request"]==dict(tool=name,first=first,last=end),"wrong request")
            returned=packet[name][first-61:end-60]
            require(encode(e["returned"])==encode(returned),"wrong response")
            v[name]=returned
            rows+=len(returned)
    ans=history[-1]["answer"]
    return dict(finding=ans["finding"], step=ans["at_step"], calls=len(history)-1,
                rows=rows, refs=count, located=ans["at_step"] is not None)


def summarize(group):
    def hits(mode,subset):
        return sum(row["scores"][mode]["located"] for row in subset)
    gate=[r for r in group if r["gate"]]
    eligible=[r for r in gate if r["layer"]]
    delayed=[r for r in eligible if r["lag"]>0]
    paired=[r for r in delayed if r["clean_passed"]]
    quiet=[r for r in group if not r["gate"] and r["layer"]]
    metrics={}
    for mode in MODES:
        totals={k:sum(r["scores"][mode][k] for r in group) for k in ("calls","rows","refs","located")}
        metrics[mode]=dict(**totals, gate_hits=hits(mode,eligible), delayed_hits=hits(mode,delayed),
                           paired_delayed_hits=hits(mode,paired), quiet_hits=hits(mode,quiet),
                           unsupported=0)
    return dict(views=len(group),gate=len(gate),locatable_gate=len(eligible),delayed=len(delayed),
                lag=Counter(r["lag"] for r in eligible),paired_delayed=len(paired),
                quiet_locatable=len(quiet),unsampled=sum(r["hidden_target"] for r in group),
                unsampled_gate=sum(r["hidden_target"] for r in gate),metrics=metrics)


def grade(batch,run,out):
    design=verify(batch)
    jobs,skipped=cases(batch)
    receipt=json.loads((run/"receipt.json").read_bytes())
    log=run/"submissions.jsonl"
    require(receipt["batch"]==sha(batch/"receipt.json") and receipt["submissions"]==sha(log)
            and receipt["excluded"]==skipped and receipt["views"]==len(jobs),"changed input")
    for n,h in receipt["sources"].items():
        require(h==sha(HERE/n),"changed grading source")
    rows=[]
    decisions={}
    for job,line in zip(jobs,log.read_bytes().splitlines(),strict=True):
        layout,name,t,clean,phase=job
        f=design["fixtures"][name]
        packet=visible(t,phase)
        end=packet["observations"][-1]
        truth=physical(t,f,phase)
        histories=json.loads(line)
        require(set(histories)==set(MODES),"missing policy")
        scores={}
        for mode,h in histories.items():
            for e in h:
                key=(mode,e["view"])
                action=encode({k:v for k,v in e.items() if k!="returned"})
                require(decisions.setdefault(key,action)==action,"different actions on identical input")
            scores[mode]=replay(packet,mode,h,truth)
        step=f.get("step")
        rows.append(dict(seed=layout["seed"],stratum=layout["stratum"],name=name,phase=phase,
            gate=not end["allow"],end=end["step"],trigger=step,layer=truth[0],success=t["success"],
            lag=end["step"]-step if step else None,hidden_target="at" in f and not truth[0],
            clean_passed=clean["checks"][end["step"]]["gate"]["allow"],scores=scores))
    report={str(p):summarize([r for r in rows if r["phase"]==p]) for p in design["phases"]}
    out.mkdir(parents=True,exist_ok=False)
    path=out/"cases.jsonl"
    with path.open("x") as file:
        for r in rows:
            file.write(encode(r)+"\n")
    write(out/"verification.json",dict(split=design["split"],starts=len(design["layouts"]),
          receipt=sha(run/"receipt.json"),cases=sha(path),skipped=skipped,by_phase=report))
    for phase,v in report.items():
        print(phase, {k:u for k,u in v.items() if k!="metrics"})
        print({m:(s["gate_hits"],s["quiet_hits"],s["calls"],s["rows"]) for m,s in v["metrics"].items()})


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("batch","run","out"):
        p.add_argument("--"+k,type=Path,required=True)
    grade(**vars(p.parse_args()))
