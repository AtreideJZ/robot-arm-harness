"""Stateless calibration respondent. Input: a single JSON snapshot, without the trial ID."""
import json


def respond(snapshot):
    visible=json.loads(snapshot)
    previous,end=visible["observations"][-2:]
    step=end["step"]
    refs=[]
    def cite(source,row,*fields):
        for k in fields:
            refs.append([source,row["step"],row["ms"],k,row[k]])
    cite("observations",end,"stage","allow","joints")
    if not end["allow"]:
        symptom="gate_stop"
    else:
        # Development convention for the first release sample only.
        symptom="opened" if sum(end["joints"])-sum(previous["joints"])>=.015 else "opening_delayed"
    claim="no_signal" if symptom=="opened" else "unknown"
    nxt="commands"
    cmd=next((r for r in visible.get("commands",[]) if r["step"]==step),None)
    if cmd:
        cite("commands",cmd,"contract","skill","buffer","sent")
        if cmd["skill"]!=cmd["buffer"] or cmd["buffer"]!=cmd["sent"]:
            claim="send"
        nxt="target_reads"
    readings=next((r for r in visible.get("target_reads",[]) if r["step"]==step),None)
    if readings:
        nxt="more_evidence"
        cite("target_reads",readings,"end_ms")
        refs.append(["target_reads",step,readings["ms"],"sample_count",len(readings["samples"])])
        for sample in readings["samples"]:
            refs.append(["target_reads",step,sample["ms"],"target",sample["target"]])
            if cmd and any(q+cmd["sent"][3]!=y for q,y in
                           zip(reversed(previous["joints"]),sample["target"],strict=True)):
                claim="target"
    if end["stage"]=="release" or (readings and readings["samples"]):
        cite("observations",previous,"joints")
    for r in visible.get("audit_targets",[]):
        if r["step"]==step:
            cite("audit_targets",r,"written","held")
            if r["written"]!=r["held"]:
                claim="target"
    if claim=="no_signal":
        plan=("none","unseen_transient","leave_unchanged","new_discrepancy")
    elif claim=="send":
        plan=("compare","additional_downstream_fault","toggle_send_check","sent_still_wrong")
    elif claim=="target":
        plan=("compare","additional_motion_fault","toggle_readback","target_still_wrong")
    else:
        plan=(nxt,"unseen_target_or_motion","replay_with_dense_reads","targets_match_throughout")
    return dict(symptom=symptom,finding=claim,next=plan[0],alternative=plan[1],
                test=plan[2],falsifier=plan[3],refs=refs)

