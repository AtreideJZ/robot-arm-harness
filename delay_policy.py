"""Policy side. No layout, phase label, case ID, injection metadata or grader."""
import json

from query_agent import decide
from query_lab import Interview

MODES = ("last", "three", "all", "audit")


def choose(mode, snapshot):
    if mode not in MODES:
        raise ValueError("unknown window")
    view=json.loads(snapshot)
    end=view["observations"][-1]["step"]
    event=decide("adaptive",snapshot)
    answer=event["answer"]
    answer["at_step"]=end if answer["finding"] in ("send","target") else None
    if mode=="last":
        return event

    # Audit also searches trajectories that ended the observation window normally.
    if mode=="audit" and answer["finding"]=="no_signal" and "target_reads" not in view:
        tool="commands" if "commands" not in view else "target_reads"
        event.update(reason="audit_even_if_quiet", request=dict(tool=tool,first=61,last=end))
    if event["request"]:
        event["request"]["first"]=max(61,end-2) if mode=="three" else 61

    obs={r["step"]:r for r in view["observations"]}
    reads={r["step"]:r for r in view.get("target_reads",[])}
    for cmd in view.get("commands",[]):
        step=cmd["step"]
        previous=obs[step-1]
        r=reads.get(step)
        expected=[q+cmd["sent"][3] for q in previous["joints"][::-1]]
        if cmd["skill"]!=cmd["sent"]:
            finding="send"
            plan=("additional_downstream_fault","toggle_send_check","sent_still_wrong")
        elif r and any(x["target"]!=expected for x in r["samples"]):
            finding="target"
            plan=("additional_motion_fault","toggle_readback","target_still_wrong")
        else:
            continue
        if step!=end:
            for field in ("contract","skill","buffer","sent"):
                answer["refs"].append(["commands",step,cmd["ms"],field,cmd[field]])
            if finding=="target":
                answer["refs"].append(["observations",step-1,previous["ms"],"joints",previous["joints"]])
                for sample in r["samples"]:
                    answer["refs"].append(["target_reads",step,sample["ms"],"target",sample["target"]])
        answer.update(finding=finding, at_step=step, next="compare", alternative=plan[0],
                      test=plan[1], falsifier=plan[2])
        event.update(reason=finding+"_conflict",request=None)
        return event
    return event


def solve(packet,mode):
    s=Interview(packet)
    while not s.commit(choose(mode,s.snapshot())):
        pass
    return s.sealed()
