"""Bounded local verification policy. Neither stage sees fixture names or other arms."""
import json


def question(answer):
    # Deliberately omit the old proposed next step, test and falsifier.
    return json.dumps({k:answer[k] for k in ("symptom","finding","at_step","refs")},
                      sort_keys=True,allow_nan=False)


def propose(snapshot):
    q=json.loads(snapshot)
    if set(q)!={"symptom","finding","at_step","refs"}:
        raise ValueError("unexpected diagnostic field")
    symptom,layer,i=q["symptom"],q["finding"],q["at_step"]
    evidence={(src,step,k):v for src,step,_,k,v in q["refs"]}
    if symptom not in ("gate_stop","opened","opening_delayed") or layer not in (
            "no_signal","unknown","send","target"):
        raise ValueError("invalid diagnosis")
    if layer in ("send","target"):
        if type(i) is not int:
            raise ValueError("missing step")
        sent=evidence["commands",i,"sent"][3]
        desired=evidence["commands",i,"skill"][3]
        buffer=evidence["commands",i,"buffer"][3]
        if layer=="send":
            if sent==desired or sent!=buffer:
                raise ValueError("no recorded send conflict")
        else:
            before=evidence["observations",i-1,"joints"]
            if sent!=desired or [q+sent for q in before[::-1]]==evidence["target_reads",i,"target"]:
                raise ValueError("no recorded target conflict")
    elif i is not None:
        raise ValueError("unsubstantiated localization")
    if symptom=="opened":
        return dict(action="none",reason="quiet_conflict" if i else "quiet",
                    prediction="repeat_without_change",falsifier="trajectory_differs")
    if layer=="send":
        return dict(action="send",reason="command_evidence",prediction="correct_command_and_place",
                    falsifier="still_wrong_or_uncontrolled")
    if layer=="target":
        return dict(action="target",reason="read_evidence",prediction="correct_target_and_place",
                    falsifier="still_wrong_or_uncontrolled")
    return dict(action="dense",reason="missing_evidence",prediction="seek_target_disagreement",
                falsifier="no_sampled_disagreement")


def conclude(action, original, trial):
    """Use one experiment only. Unobserved intervals cannot establish absence of a fault."""
    if action=="none":
        return "no_change_requested"
    if action=="dense":
        return "new_target_evidence" if trial["observed_mismatch"] else "unresolved"
    changed=trial["command_restored" if action=="send" else "target_restored"]
    if not changed:
        return "not_tested"
    if original["controlled"]:
        return "already_controlled" if trial["controlled"] else "regression"
    return "supported_here" if trial["controlled"] else "correction_insufficient"
