"""Phase 2.1. Keep the original Move sequence and lift check unchanged."""
from collections.abc import Callable

import numpy as np

import arm
from .contracts import InvalidAction, PublicObs, StepResult, TaskSpec
from .fetch import open_fetch


def execute(spec: TaskSpec, obs: PublicObs, step: Callable[[str, np.ndarray], StepResult]):
    moves = arm.plan(spec.task, {"achieved_goal": np.asarray(obs.block_xyz_m),
                                 "desired_goal": np.asarray(spec.goal_xyz_m)})
    for move in moves:
        start = np.asarray(obs.grip_xyz_m)
        for i in range(move.steps):
            proposal = arm.command(move, start, np.asarray(obs.grip_xyz_m), i)
            try:
                outcome = step(move.stage, proposal)
            except InvalidAction:
                return "invalid_action"
            if outcome.terminated or outcome.truncated:
                return "terminated" if outcome.terminated else "truncated"
            obs = outcome.obs
        if move.stage == "lift" and obs.block_xyz_m[2] - spec.reference_z_m < .08:
            return "lift_not_confirmed"
    return "plan_complete"


def run(task, seed, *, events=None):
    with open_fetch(task, seed, events=events) as episode:
        reason = execute(episode.spec, episode.observation, episode.step)
    return episode.result(reason)
