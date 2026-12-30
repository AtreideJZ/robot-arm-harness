"""Schedule admitted skills and retain the original phase 2 control path."""
from collections.abc import Callable
from dataclasses import asdict, replace

import numpy as np

from .checks import Checks, Intent
from .checkpoints import CheckpointTask, OnlineCheckpointTask, OrderUpdate, ORDERS, arrival
from .contracts import InvalidAction, PublicObs, StepResult, TaskSpec
from .dispatch import Planning
from .fetch import open_fetch
from .planner import Decision, LiftEvidence, RunState, decide
from .route_score import score_route
from .skills import Cursor, recovery_steps, validate_start


def execute(spec: TaskSpec, obs: PublicObs, step: Callable[[str, np.ndarray], StepResult],
            *, decisions=None, checks=None, planning: Planning | None = None, visit_last=None):
    validate_start(spec, obs)
    if visit_last is not None and (not isinstance(spec, OnlineCheckpointTask) or visit_last not in ("A", "B")):
        raise ValueError("A late order requirement needs online selection and checkpoint A or B")
    if isinstance(spec, CheckpointTask) and (planning is None or spec.max_retries):
        raise ValueError("Checkpoint tasks require a planner and no retries")
    if planning is not None and (checks is None or not checks.enforce):
        raise ValueError("A replaceable planner requires active checks")
    state = RunState(obs)
    active = None
    update = None

    def record(choice, **details):
        if decisions is not None:
            if isinstance(spec, CheckpointTask):
                details.update(target_id=choice.target, visited=state.visited)
            decisions.append(dict(decision_id=len(decisions) + 1, attempt_id=state.attempt_id,
                                  env_step=state.obs.step, remaining_steps=spec.max_steps - state.obs.step,
                                  completed_skill=state.completed, active_skill=active.skill if active else None,
                                  lift=asdict(state.lift) if state.lift else None,
                                  next_skill=choice.skill, reason=choice.reason, **details))

    def stop(reason):
        record(Decision(None, reason))
        return reason

    while True:
        if active is None:
            required = None
            if planning is not None:
                if (spec.task, state.completed) in (("place", "Place"), ("hold", "Hold")):
                    return stop("plan_complete")
                choice, required = planning.choose(spec, state, checks, update=update)
                if (visit_last is not None and update is None and state.completed == "Pick"
                        and choice.skill == "CarryTo"):
                    # The original proposal has passed full admission. Sign, then withdraw
                    # before constructing a cursor. A failed replacement can never fall back.
                    original = planning.events[-1]
                    version = checks.gate.new_plan()
                    original["issued_version"] = version
                    update = OrderUpdate(visit_last, tuple(original["proposal"]["plan"]), version)
                    checks.gate.revoke()
                    stale = Intent("carry", state.obs.step, state.attempt_id, version)
                    denial = checks.gate.review(stale, checks.check, state.obs.step)
                    original["withdrawal"] = dict(step=state.obs.step, visit_last=visit_last,
                                                  intent=asdict(stale), gate=asdict(denial))
                    if denial.allow or denial.reason != "stale_plan":
                        return stop("revocation_failed")
                    continue
            else:
                choice = decide(spec, state)
                if (choice.reason == "lift_not_confirmed" and spec.max_retries
                        and checks is not None and checks.enforce):
                    required = recovery_steps(spec.task)
                    advice = checks.gate.review_retry(checks.check, checks.initial, state.obs, required)
                    choice = Decision("Pick" if advice.allow else None, advice.reason)
            if required is not None:
                record(choice, required_steps=required, evidence=asdict(checks.check),
                       next_attempt=state.attempt_id + 1 if choice.skill else None,
                       block_xyz_m=state.obs.block_xyz_m)
                if choice.skill:
                    state = RunState(state.obs, attempt_id=state.attempt_id + 1)
                    checks.restart(state.obs, state.attempt_id)
            else:
                record(choice)
            if choice.skill is None:
                return choice.reason
            target = choice.target
            active = Cursor.start(choice.skill, spec, state.obs, target)
            if checks is not None:
                version = checks.gate.new_plan()
                if planning is not None:
                    planning.events[-1]["issued_version"] = version
        if state.obs.step >= spec.max_steps:
            return stop("budget_exhausted")

        stage = active.move.stage
        if checks is not None:
            intent = Intent(stage, state.obs.step, state.attempt_id, version)
            advice = checks.before(intent, state.obs.step)
            if checks.enforce and not advice.allow:
                record(Decision(None, "gate_blocked"), blocked_stage=stage,
                       gate_reason=advice.reason, rejected_step=state.obs.step + 1)
                return "gate_blocked"
        if target is not None:
            previous = state.obs, checks.check
        try:
            proposal = active.propose(state.obs)
            outcome = step(stage, proposal, target_id=target) if target is not None else step(stage, proposal)
        except InvalidAction:
            return stop("invalid_action")

        if planning is not None:
            planning.executed(stage, outcome.obs.step)
        if checks is not None:
            checks.after(stage, outcome.obs, lift_complete=(
                stage == "lift" and active.offset + 1 == active.move.steps))
        ended = outcome.terminated or outcome.truncated
        if not ended and outcome.obs.step != state.obs.step + 1:
            return stop("observation_out_of_sequence")

        # Commit only public observations. The first release command retires the lift.
        state = replace(state, obs=outcome.obs, lift=None if stage == "release" else state.lift)
        if ended:
            return stop("terminated" if outcome.terminated else "truncated")
        following = active.advance(state.obs)
        if following is None:
            state = replace(state, completed=active.skill)
            if active.skill == "Pick":
                rise = state.obs.block_xyz_m[2] - spec.reference_z_m
                state = replace(state, lift=LiftEvidence(state.attempt_id, state.obs.step, rise))
            elif active.skill == "CarryTo":
                proof = arrival(spec, target, previous, (state.obs, checks.check), state.attempt_id)
                planning.events[-1]["arrival"] = proof
                if not proof["confirmed"]:
                    return stop("checkpoint_not_confirmed")
                state = replace(state, visited=(*state.visited, target))
        active = following


def run(task, seed, *, events=None, decisions=None, checks=None, drop_step=None,
        enforce=False, retry_once=False, max_steps=50, miss=None, planning: Planning | None = None,
        order=None, goal_xy=None, online=False, visit_last=None):
    if visit_last is not None and (not online or visit_last not in ("A", "B")):
        raise ValueError("A late order requirement needs online selection and checkpoint A or B")
    guided = online or order is not None
    if goal_xy is not None and not guided:
        raise ValueError("A custom goal requires a checkpoint task")
    if order is not None and (online or order not in ORDERS):
        raise ValueError("Use online selection or a fixed AB or BA order")
    if guided and (planning is None or retry_once or drop_step is not None or miss is not None):
        raise ValueError("Checkpoint tasks require an active planner and no retry or fault fixture")
    if online:
        decisions = [] if decisions is None else decisions
        first_record = len(decisions)
    if planning is not None and not enforce:
        raise ValueError("A replaceable planner requires active checks")
    if retry_once and not enforce:
        raise ValueError("A retry requires active checks")
    with open_fetch(task, seed, events=events, drop_step=drop_step, miss=miss,
                    max_steps=max_steps, max_retries=int(retry_once), goal_xy=goal_xy) as episode:
        task_type = OnlineCheckpointTask if online else CheckpointTask
        spec = task_type.from_task(episode.spec) if guided else episode.spec
        guard = None
        if enforce or checks is not None:
            guard = Checks(spec, episode.observation,
                           checks if checks is not None else [], enforce=enforce)
        reason = execute(spec, episode.observation, episode.step,
                         decisions=decisions, checks=guard, planning=planning, visit_last=visit_last)
        if guard is not None:
            guard.finish(reason)
    result, trace = episode.result(reason)
    if online:
        # Bind scoring to the scheduler's first admitted target, even if motion later fails.
        first = next((d["target_id"] for d in decisions[first_record:]
                      if d["next_skill"] == "CarryTo"), None)
        order = next((o for o in ORDERS if o[0] == first), None)
    if guided:
        result = score_route(spec, order, trace, result, visit_last=visit_last)
    return result, trace
