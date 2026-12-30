"""3.6.1 local policies. The only per-case input is one serialized, visible snapshot."""
import json

from blind_control import respond


def decide(strategy, snapshot):
    view = json.loads(snapshot)
    answer = respond(snapshot)
    if strategy == "unknown":
        answer.update(finding="unknown", next="commands", alternative="unseen_target_or_motion",
                      test="replay_with_dense_reads", falsifier="targets_match_throughout")
    # An earlier interval never establishes consistency at the symptom step.
    end = view["observations"][-1]["step"]
    has_reference = any(row["step"] == end for row in view.get("commands", []))
    if answer["finding"] == "unknown":
        answer["next"] = next((name for name in ("commands", "target_reads")
                               if name not in view), "more_evidence")

    def stop(reason):
        return dict(answer=answer, reason=reason, request=None)

    def ask(tool, reason, full=False):
        last = view["observations"][-1]["step"]
        return dict(answer=answer, reason=reason, request=dict(
            tool=tool, first=61 if full else last, last=last))

    if strategy in ("unknown", "motion", "given"):
        return stop("baseline")
    if strategy == "fixed":
        for tool in ("commands", "target_reads"):
            if tool not in view:
                return ask(tool, "fixed_order", full=True)
        return stop("fixed_complete")
    if strategy not in ("adaptive", "reads_first"):
        raise ValueError("unknown strategy")
    if answer["finding"] == "no_signal":
        return stop("no_visible_alarm")
    if answer["finding"] == "send":
        return stop("send_conflict")
    if answer["finding"] == "target":
        return stop("target_conflict")
    if strategy == "reads_first" and "target_reads" not in view:
        return ask("target_reads", "reverse_order")
    if "commands" not in view:
        return ask("commands", "need_sent_reference")
    if "target_reads" not in view:
        return ask("target_reads", "send_consistent" if has_reference else "missing_end_command")
    return stop("insufficient_evidence")
