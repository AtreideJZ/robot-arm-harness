"""Derive legal skill transitions from scheduler-owned evidence, before Cursor.start."""
from dataclasses import dataclass
from math import isclose, isfinite

from .checks import Checks, Intent
from .checkpoints import CheckpointTask, OnlineCheckpointTask, ORDERS, remaining, token
from .contracts import TaskSpec
from .planner import DecisionContext, Proposal, RunState, UpdatedContext
from .skills import STEPS, Skill, recovery_steps


@dataclass(frozen=True, slots=True)
class Options:
    # The skill sequence fixes the cost. CarryTo targets may still be permuted.
    plan: tuple[Skill, ...]
    reason: str
    required_steps: int = 0
    retry: bool = False
    gate_blocked: bool = False
    targets: tuple[str, ...] = ()

    @property
    def candidates(self):
        return tuple(map(token, self.targets)) if self.targets else self.plan[:1]


def available(spec: TaskSpec, state: RunState, checks: Checks, *, update=None) -> Options:
    gate, check, obs = checks.gate, checks.check, state.obs
    if not checks.enforce or gate.spec != spec:
        return Options((), "inactive_guard")
    if (gate.attempt_id != state.attempt_id
            or not 1 <= state.attempt_id <= min(spec.max_retries + 1, 2)):
        return Options((), "invalid_attempt")
    if obs.goal_xyz_m != spec.goal_xyz_m:
        return Options((), "goal_changed")
    if (check is None or check.step != obs.step or check.attempt_id != state.attempt_id
            or check.reason == "missing_or_stale_sample"):
        return Options((), "stale_evidence")
    if obs.step >= spec.max_steps:
        return Options((), "budget_exhausted")

    finish = "Place" if spec.task == "place" else "Hold"
    tail = (STEPS["lower"] + STEPS["release"] + STEPS["retract"]
            if finish == "Place" else STEPS["hold"])
    guided = isinstance(spec, CheckpointTask)
    if state.visited and (not guided or state.completed != "CarryTo" or not any(
            state.visited == (*order, "goal")[:len(state.visited)] for order in ORDERS)):
        return Options((), "invalid_progress")
    todo = remaining(state.visited) if guided else ()
    transport = ("CarryTo",) * len(todo) if guided else ("Carry",)
    targets = tuple(k for k in todo if k != "goal") or todo
    if update is not None:
        if (not isinstance(spec, OnlineCheckpointTask) or state.completed not in ("Pick", "CarryTo")
                or (state.visited and state.visited[0] == update.visit_last)):
            return Options((), "order_constraint")
        if not state.visited:
            targets = tuple(k for k in targets if k != update.visit_last)
    cost = len(transport) * STEPS["carry"] + tail
    if state.completed is None:
        if (obs.step != 0 or state.attempt_id != 1 or state.lift is not None
                or check.stage != "reset" or check.verdict != "unknown"):
            return Options((), "invalid_start")
        required = recovery_steps(spec.task) + (len(transport) - 1) * STEPS["carry"]
        option = Options(("Pick", *transport, finish), "task_start", required)
    else:
        lift = state.lift
        if (lift is None or not isfinite(lift.rise_m) or lift.attempt_id != state.attempt_id
                or not 0 < lift.step <= obs.step):
            return Options((), "stale_evidence")
        if state.completed == "Pick":
            if (check.stage != "lift" or lift.step != obs.step or check.block_rise_m is None
                    or (check.verdict == "held" and (check.anchor_step is None
                        or not 0 < check.anchor_step < obs.step or check.hand_rise_m is None
                        or not check.hand_rise_m >= gate.limits.lift_m))
                    or not isclose(lift.rise_m, obs.block_xyz_m[2] - spec.reference_z_m,
                                   rel_tol=0., abs_tol=1e-12)
                    or not isclose(check.block_rise_m, lift.rise_m, rel_tol=0., abs_tol=1e-12)):
                return Options((), "inconsistent_lift_evidence")
            if check.verdict == "empty":
                if guided:
                    return Options((), "retry_disabled")
                required = recovery_steps(spec.task)
                advice = gate.review_retry(check, checks.initial, obs, required)
                return Options(("Pick", "Carry", finish) if advice.allow else (),
                               advice.reason, required, retry=True)
            stage = "carry"
            option = Options((*transport, finish), "lift_confirmed", cost, targets=targets)
        elif state.completed == ("CarryTo" if guided else "Carry"):
            segments = len(state.visited) if guided else 1
            if (check.stage != "carry" or check.anchor_step != lift.step
                    or not segments or obs.step - lift.step != segments * STEPS["carry"]):
                return Options((), "stale_evidence")
            if todo:
                stage = "carry"
                option = Options((*transport, finish), "checkpoint_confirmed", cost, targets=targets)
            else:
                stage = "lower" if finish == "Place" else "hold"
                option = Options((finish,), "table_target" if finish == "Place" else "air_target", tail)
        else:
            return Options((), "invalid_transition")

        # Reuse stage-level safety limits without advancing the plan version or the log.
        advice = gate.preview(Intent(stage, obs.step, state.attempt_id, gate.version), check, obs.step)
        if not advice.allow:
            return Options((), advice.reason, gate_blocked=True)
        if lift.rise_m < gate.limits.lift_m:
            return Options((), "lift_not_confirmed")
    # Finishing on the TimeLimit step also truncates the episode.
    if spec.max_steps - obs.step <= option.required_steps:
        return Options((), "plan_budget_insufficient", option.required_steps)
    return option


def rejection(ctx: DecisionContext, reply: Proposal, options: Options) -> str | None:
    """Validate even typed replies. Never coerce a stage, skill, target or version."""
    if (type(reply) is not Proposal or type(reply.request_id) is not str
            or any(type(n) is not int for n in
                   (reply.plan_version, reply.attempt_id, reply.based_on_step))
            or type(reply.skill) is not str
            or (reply.target is not None and type(reply.target) is not str)
            or type(reply.plan) is not tuple or any(type(s) is not str for s in reply.plan)):
        return "malformed_proposal"
    if reply.estimates_m is not None and (
            not isinstance(ctx.spec, OnlineCheckpointTask) or ctx.state.completed != "Pick"
            or reply.skill != "CarryTo" or type(reply.estimates_m) is not tuple
            or len(reply.estimates_m) != 2 or any(type(x) is not float or not isfinite(x) or x < 0
                                                 for x in reply.estimates_m)):
        return "malformed_proposal"
    if reply.request_id != ctx.request_id:
        return "stale_request"
    if reply.plan_version != ctx.plan_version:
        return "stale_plan"
    if reply.attempt_id != ctx.state.attempt_id:
        return "stale_attempt"
    if reply.based_on_step != ctx.state.obs.step:
        return "stale_evidence"
    if reply.skill in ("Stop", "Refuse"):
        return None if reply.target is None and not reply.plan else "malformed_proposal"
    if reply.skill in STEPS:
        return "stage_not_skill"
    guided = isinstance(ctx.spec, CheckpointTask)
    if reply.skill not in ("Pick", "Carry", "Place", "Hold") and not (guided and reply.skill == "CarryTo"):
        return "unknown_skill"
    if reply.skill == "CarryTo":
        if reply.target not in ("A", "B", "goal"):
            return "invalid_target"
    elif reply.target != ("block" if reply.skill == "Pick" else "goal"):
        return "invalid_target"
    if not options.plan:
        return options.reason
    if reply.skill != options.plan[0]:
        if reply.skill == "Pick" and ctx.check.verdict == "held":
            return "already_held"
        if reply.skill in ("Place", "Hold") and options.plan[0] not in ("Place", "Hold"):
            return "carry_required"
        return "invalid_transition"
    if guided and "CarryTo" in options.plan:
        if isinstance(ctx.spec, OnlineCheckpointTask) and reply.skill == "Pick":
            expected = ("Pick", *ctx.spec.deferred, options.plan[-1])
            return None if reply.plan == expected else "invalid_plan"
        if (isinstance(ctx, UpdatedContext) and not ctx.state.visited
                and reply.target == ctx.update.visit_last):
            return "order_constraint"
        if reply.skill == "CarryTo" and reply.target not in options.targets:
            return "checkpoint_required" if reply.target == "goal" else "already_visited"
        # Validate the whole suffix independently, including its consistency with the next ID.
        for order in ORDERS:
            route = (*order, "goal")
            n = len(ctx.state.visited)
            if route[:n] != ctx.state.visited:
                continue
            if reply.skill == "CarryTo" and reply.target != route[n]:
                continue
            prefix = ("Pick",) if reply.skill == "Pick" else ()
            if reply.plan == (*prefix, *map(token, route[n:]), options.plan[-1]):
                return None
        return "invalid_plan"
    if reply.plan != options.plan:
        return "invalid_plan"
    return None
