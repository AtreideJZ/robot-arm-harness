"""3.6.4. Offline review after one trial. No access to unchosen alternatives."""
import json

MODES = ("once", "preplanned", "retry", "adaptive", "direct")
# Every evaluation starts with the original 3.6.3 choice, except the direct control.
def first(mode, action):
    if mode not in MODES or action not in ("none","send","target","dense"):
        raise ValueError("invalid policy or first choice")
    return "fast" if mode=="direct" and action=="target" else action


def feedback(diagnosis, action, result):
    # The offline evaluator returns only quality, readback and command receipts.
    # No treatment labels from the injector, substep truth, or outcomes of other arms.
    return json.dumps(dict(action=action, finding=diagnosis["finding"],
                           controlled=result["controlled"], early_touch=result["touch"] is not None,
                           corrections=result["target_restored"], discrepancies=result["observed_mismatch"]),
                      sort_keys=True, allow_nan=False)


def choose(mode, snapshot):
    s=json.loads(snapshot)
    if set(s)!={"action","finding","controlled","early_touch","corrections","discrepancies"}:
        raise ValueError("unexpected feedback")
    a=s["action"]
    if mode not in MODES or a not in ("none","send","target","dense","fast"):
        raise ValueError("invalid input")
    def decision(action,reason):
        return dict(action=action,reason=reason)
    if mode in ("once","direct"):
        return decision(None,"single_trial")
    if mode=="preplanned":
        return decision("fast" if a in ("dense","target") else None,"first_action_only")
    if s["controlled"]:
        return decision(None,"verified")
    if mode=="retry":
        return decision("fast","retry_any_failure")
    if a=="dense":
        if s["discrepancies"]:
            return decision("fast","new_target_evidence")
        return decision(None,"unresolved")
    if a=="target" and s["corrections"] and s["discrepancies"]:
        return decision("fast","check_response_time")
    if a=="none" and s["early_touch"] and s["finding"] in ("send","target"):
        return decision(s["finding"],"quality_gap")
    return decision(None,"unresolved")


def outcome(action, first_result, last):
    if action is None:
        return "hold" if first_result["controlled"] else "unresolved"
    if first_result["controlled"]:
        return "retained" if last["controlled"] else "regression"
    changed=last["command_restored" if action=="send" else "target_restored"]
    if not changed:
        return "no_effect"
    return "improved" if last["controlled"] else "insufficient"
