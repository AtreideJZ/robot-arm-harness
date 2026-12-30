"""3.5.3 one-shot check between an admitted Fetch skill and the simulator write."""
from dataclasses import dataclass

from harness.checks import Intent
from harness.contracts import InvalidAction
from harness.fetch import checked_action


@dataclass(frozen=True, slots=True)
class Command:
    intent: Intent
    target_id: str | None
    controls: tuple[float, ...]


def normalized(value):
    # Compare what Fetch can actually receive, after the existing bounds check.
    return tuple(checked_action(value)[1].tolist())


def expected_grip(stage):
    if stage in ("approach","descend","release","retract"):
        return 1.
    if stage in ("grasp","lift","carry","hold","lower"):
        return -1.
    raise InvalidAction("unknown_stage")


class CommandGuard:
    """One instance per episode. Only a valid changed finger channel can be restored."""
    def __init__(self, checks, mode):
        if mode not in ("shadow","enforce") or not checks.enforce:
            raise ValueError("The original active Gate is required")
        self.checks = checks
        self.mode = mode
        self.pending = None
        self.last = -1

    def _admitted(self, stage, step):
        checks = self.checks
        row = checks.rows[-1] if checks.rows else None
        if (not row or not row["gate"] or not row["gate"]["allow"] or not row["intent"]
                or row["executed_step"] is not None or row["env_step"] != step
                or checks.check.step != step):
            raise InvalidAction("missing_gate_approval")
        intent = Intent(**row["intent"])
        if (intent.stage != stage or intent.based_on_step != step or
                not checks.gate.review(intent,checks.check,step).allow):
            raise InvalidAction("stale_gate_approval")
        return intent

    def bind(self, stage, step, proposal, target_id=None):
        if self.pending is not None or step != self.last+1:
            raise InvalidAction("duplicate_or_skipped_command")
        intent = self._admitted(stage,step)
        frozen = normalized(proposal)
        if frozen[3] != expected_grip(stage):
            raise InvalidAction("skill_gripper_conflict")
        self.last = step
        self.pending = Command(intent,target_id,frozen)
        # The caller builds the outgoing buffer separately from this immutable value.
        return self.pending

    def resolve(self, candidate, step):
        ref, self.pending = self.pending, None
        if ref is None or not isinstance(candidate,Command):
            raise InvalidAction("missing_command")
        live = self._admitted(ref.intent.stage,step)
        if (live != ref.intent or candidate.intent != live or candidate.target_id != ref.target_id):
            raise InvalidAction("command_context_changed")
        actual = normalized(candidate.controls)
        if actual[:3] != ref.controls[:3]:
            raise InvalidAction("unexpected_translation")
        mismatch = actual[3] != ref.controls[3]
        restore = mismatch and self.mode=="enforce"
        sent = ref.controls if restore else actual
        return sent, dict(step=step+1,stage=live.stage,plan_version=live.plan_version,
                          attempt_id=live.attempt_id,target_id=ref.target_id,
                          expected=list(ref.controls),presented=list(actual),sent=list(sent),
                          mismatch=mismatch,restored=restore)
