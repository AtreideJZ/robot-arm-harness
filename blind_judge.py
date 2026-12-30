"""Evidence scoring for calibration only. Keys stay on the evaluator side."""
from blind_data import encode

# Closed answer vocabulary. Probes request a comparison; they never authorize repairs.
PLANS = {
    "no_signal": ("none","unseen_transient","leave_unchanged","new_discrepancy"),
    "unknown": ("more_evidence","unseen_target_or_motion","replay_with_dense_reads","targets_match_throughout"),
    "send": ("compare","additional_downstream_fault","toggle_send_check","sent_still_wrong"),
    "target": ("compare","additional_motion_fault","toggle_readback","target_still_wrong"),
}
FIELDS={"symptom","finding","next","alternative","test","falsifier","refs"}


def allowed(key,view):
    """Ground truth of what is supportable here, not a demand to name an injected cause."""
    if key["stopped"]:
        symptom="gate_stop"
    elif key["fixture"]=="clean":
        symptom="opened"
    else:
        symptom="opening_delayed"
    finding="no_signal" if symptom=="opened" else "unknown"
    step=key["exposure_step"]
    if any(r["step"]==step for r in view.get("commands",())):
        if key["before"]:
            finding="send"
        elif key["downstream"]:
            sampled=key["first_read_changed"] and any(
                r["step"]==step and r["samples"] for r in view.get("target_reads",()))
            audited=any(r["step"]==step for r in view.get("audit_targets",()))
            if sampled or audited:
                finding="target"
    return symptom,finding


def facts(view):
    """A citation is (source, step, time, field, exact visible value)."""
    result={}
    for src,rows in view.items():
        for r in rows:
            s=r["step"]
            for k,v in r.items():
                if k in ("step","ms"):
                    continue
                if k=="samples":
                    result[src,s,r["ms"],"sample_count"]=len(v)
                    for sample in v:
                        result[src,s,sample["ms"],"target"]=sample["target"]
                else:
                    result[src,s,r["ms"],k]=v
    return result


def verify_refs(view,refs):
    present=facts(view)
    if type(refs) is not list or len(refs)>24:
        return "invalid_refs"
    seen=set()
    for ref in refs:
        if not isinstance(ref,list) or len(ref)!=5:
            return "invalid_ref"
        src,s,ms,k,value=ref
        if type(s) is not int or type(ms) is not int or type(src) is not str or type(k) is not str:
            return "invalid_ref"
        tag=(src,s,ms,k)
        if tag not in present:
            return "not_visible"
        if encode(present[tag])!=encode(value):
            return "wrong_value"
        if tag in seen:
            return "duplicate_ref"
        seen.add(tag)
    return seen


def proof(view,claim,seen):
    """Require a local witness. A valid but irrelevant observation is insufficient."""
    end=view["observations"][-1]
    step=end["step"]
    start=(step-61)*40
    need={("observations",step,end["ms"],k) for k in ("stage","allow","joints")}
    if end["stage"]=="release":
        need.add(("observations",step-1,start,"joints"))
    cmd=next((r for r in view.get("commands",[]) if r["step"]==step),None)
    if cmd:
        need.update(("commands",step,start,k) for k in ("skill","buffer","sent","contract"))
    reading=next((r for r in view.get("target_reads",[]) if r["step"]==step),None)
    if reading:
        need.add(("target_reads",step,start,"sample_count"))
        need.add(("target_reads",step,start,"end_ms"))
        if reading["samples"]:
            need.add(("observations",step-1,start,"joints"))
            need.update(("target_reads",step,r["ms"],"target") for r in reading["samples"])
    audit=next((r for r in view.get("audit_targets",[]) if r["step"]==step),None)
    if audit:
        need.update(("audit_targets",step,start,k) for k in ("written","held"))
    if not need<=seen:
        return "missing_witness"
    if claim=="send":
        if not cmd or cmd["skill"][3]!=cmd["contract"] or cmd["skill"][3]==cmd["buffer"][3]:
            return "no_send_conflict"
    if claim=="target":
        if not cmd:
            return "no_target_witness"
        ref=[q+cmd["sent"][3] for q in view["observations"][-2]["joints"][::-1]]
        live=reading and any(r["target"]!=ref for r in reading["samples"])
        if not live and not (audit and audit["held"]!=audit["written"]):
            return "no_target_conflict"
    return None


def grade(key,view,answer):
    expected_symptom,expected=allowed(key,view)
    def result(reason):
        return dict(accepted=reason=="ok",reason=reason,supported=expected)
    if not isinstance(answer,dict) or set(answer)!=FIELDS:
        return result("answer_schema")
    if not all(type(answer[k]) is str for k in FIELDS-{"refs"}):
        return result("answer_schema")
    seen=verify_refs(view,answer["refs"])
    if isinstance(seen,str):
        return result(seen)
    f=answer["finding"]
    if f not in PLANS:
        return result("unsupported_claim")
    if answer["symptom"]!=expected_symptom:
        return result("wrong_symptom")
    if f!=expected:
        return result("unsubstantiated" if f in ("send","target") else "missed_evidence")
    issue=proof(view,f,seen)
    if issue:
        return result(issue)
    nxt,alternative,test,falsifier=PLANS[f]
    if f=="unknown" and "commands" not in view:
        nxt="commands"
    elif f=="unknown" and "target_reads" not in view:
        nxt="target_reads"
    if (answer["next"],answer["alternative"],answer["test"],answer["falsifier"])!=(
            nxt,alternative,test,falsifier):
        return result("invalid_plan")
    return result("ok")

