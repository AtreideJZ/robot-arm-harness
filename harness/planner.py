"""Public boundary of the skill planner. No simulator, actuator or scorer handles."""
from dataclasses import dataclass, replace
from math import dist, isclose, isfinite
from typing import Protocol

from .checks import Check, LIFT_MIN_M
from .checkpoints import ORDERS, OnlineCheckpointTask, OrderUpdate, remaining, token
from .contracts import PublicObs, TaskSpec
from .skills import Skill


@dataclass(frozen=True, slots=True)
class LiftEvidence:
    """The original lift test, not a continuous estimate of possession."""
    attempt_id: int
    step: int
    rise_m: float


@dataclass(frozen=True, slots=True)
class RunState:
    obs: PublicObs
    completed: Skill | None = None
    lift: LiftEvidence | None = None
    attempt_id: int = 1
    visited: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Decision:
    skill: Skill | None
    reason: str
    target: str | None = None


def decide(spec: TaskSpec, state: RunState) -> Decision:
    """Pure planning at skill boundaries. A stop never generates an action."""
    if state.obs.step >= spec.max_steps:
        return Decision(None, "budget_exhausted")
    if state.completed is None:
        if state.obs.step != 0 or state.lift is not None:
            return Decision(None, "invalid_start")
        return Decision("Pick", "task_start")
    if state.completed in ("Pick", "Carry"):
        proof = state.lift
        if proof is None or not isfinite(proof.rise_m):
            return Decision(None, "lift_evidence_missing")
        if proof.attempt_id != state.attempt_id or not 0 < proof.step <= state.obs.step:
            return Decision(None, "lift_evidence_stale")
        rise = proof.rise_m
        if state.completed == "Pick":
            if proof.step != state.obs.step:
                return Decision(None, "lift_evidence_stale")
            rise = state.obs.block_xyz_m[2] - spec.reference_z_m
            if not isclose(proof.rise_m, rise, rel_tol=0., abs_tol=1e-12):
                return Decision(None, "lift_evidence_conflict")
        if rise < LIFT_MIN_M:
            return Decision(None, "lift_not_confirmed")
        if state.completed == "Pick":
            return Decision("Carry", "lift_confirmed")
        if spec.task == "place":
            return Decision("Place", "table_target")
        if spec.task == "hold":
            return Decision("Hold", "air_target")
    if (spec.task, state.completed) in (("place", "Place"), ("hold", "Hold")):
        return Decision(None, "plan_complete")
    return Decision(None, "invalid_transition")


@dataclass(frozen=True, slots=True)
class Proposal:
    request_id: str
    plan_version: int
    attempt_id: int
    based_on_step: int
    skill: str
    target: str | None
    plan: tuple[str, ...]
    # Optional explanation in AB, BA order. Grants no permission to move.
    estimates_m: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class DecisionContext:
    request_id: str
    plan_version: int
    spec: TaskSpec
    state: RunState
    check: Check | None
    pending: tuple[str, ...]
    remaining_steps: int
    feedback: str | None = None
    memory_refs: tuple[str, ...] = ()
    schema: str = "fetch-planner-v1"

    def propose(self, skill: str, target: str | None = None, *later: str) -> Proposal:
        first = token(target) if skill == "CarryTo" else skill
        plan = later if skill in ("Stop", "Refuse") else (first, *later)
        return Proposal(self.request_id, self.plan_version, self.state.attempt_id,
                        self.state.obs.step, skill, target, plan)


@dataclass(frozen=True, slots=True, kw_only=True)
class PreferenceContext(DecisionContext):
    hint: str
    schema: str = "fetch-route-preference-v1"


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdatedContext(DecisionContext):
    update: OrderUpdate
    schema: str = "fetch-order-update-v1"


class Planner(Protocol):
    def propose(self, context: DecisionContext) -> Proposal: ...


@dataclass(frozen=True, slots=True)
class FixedOrderPlanner:
    """A controlled comparison: execute the assigned permutation, never optimize it."""
    order: str
    version = "fixed-order-v1"

    def __post_init__(self):
        if self.order not in ORDERS:
            raise ValueError("Expected AB or BA")

    def propose(self, context: DecisionContext) -> Proposal:
        state = context.state
        finish = "Place" if context.spec.task == "place" else "Hold"
        route = (*self.order, "goal")
        if state.visited != route[:len(state.visited)]:
            return context.propose("Refuse")
        todo = route[len(state.visited):]
        if state.completed is None:
            return context.propose("Pick", "block", *map(token, todo), finish)
        if todo:
            return context.propose("CarryTo", todo[0], *map(token, todo[1:]), finish)
        return context.propose(finish, "goal")


class _OnlinePlanner:
    """Stateless. There is exactly one free choice for two mandatory checkpoints."""

    def estimate(self, ctx, first, second):
        raise NotImplementedError

    def propose(self, context: DecisionContext) -> Proposal:
        spec, state, check = context.spec, context.state, context.check
        finish = "Place" if spec.task == "place" else "Hold"
        if not isinstance(spec, OnlineCheckpointTask):
            return context.propose("Refuse")
        if state.completed is None:
            return context.propose("Pick", "block", *spec.deferred, finish)
        if not state.visited:
            if (state.completed != "Pick" or not state.lift or state.lift.step != state.obs.step
                    or check is None or check.stage != "lift" or check.step != state.obs.step
                    or check.verdict != "held"):
                return context.propose("Stop")
            ab, ba = (self.estimate(context, *order) for order in ORDERS)
            preferred = "BA" if ba < ab - 1e-9 else "AB"
            if isinstance(context, UpdatedContext):
                # Reconsider the prior suffix using the publicly announced precedence.
                prior = next(o for o in ORDERS if tuple(map(token, o)) == context.update.previous_plan[:2])
                preferred = prior if prior[1] == context.update.visit_last else prior[::-1]
            elif isinstance(context, PreferenceContext) and context.hint == "SHORT_FIRST":
                # Only rank the same two candidates. Preserve both geometric estimates.
                preferred = min(ORDERS, key=lambda o: dist(state.obs.block_xyz_m[:2],
                                                          spec.target(o[0])[:2]))
            first, second = preferred
            choice = context.propose("CarryTo", first, token(second), token("goal"), finish)
            return replace(choice, estimates_m=(ab, ba))
        todo = remaining(state.visited)
        if todo:
            return context.propose("CarryTo", todo[0], *map(token, todo[1:]), finish)
        return context.propose(finish, "goal")


class GreedyPlanner(_OnlinePlanner):
    version = "greedy-xy-v1"

    def estimate(self, ctx, first, second):
        return dist(ctx.state.obs.block_xyz_m[:2], ctx.spec.target(first)[:2])


class GlobalPlanner(_OnlinePlanner):
    version = "global-xy-v1"

    def estimate(self, ctx, first, second):
        obs = ctx.state.obs
        a, b = ctx.spec.target(first)[:2], ctx.spec.target(second)[:2]
        return dist(obs.block_xyz_m[:2], a) + dist(a, b) + dist(b, obs.goal_xyz_m[:2])


class RulePlanner:
    """The phase 2 policy as a proposer. A request for a retry grants no permission."""
    version = "rules-v1"

    def propose(self, context: DecisionContext) -> Proposal:
        spec, state = context.spec, context.state
        choice = decide(spec, state)
        finish = "Place" if spec.task == "place" else "Hold"
        if choice.skill == "Pick" or (choice.reason == "lift_not_confirmed" and spec.max_retries):
            return context.propose("Pick", "block", "Carry", finish)
        if choice.skill == "Carry":
            return context.propose("Carry", "goal", finish)
        if choice.skill in ("Place", "Hold"):
            return context.propose(choice.skill, "goal")
        return context.propose("Stop")
