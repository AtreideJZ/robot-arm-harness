"""Own one Fetch episode and keep scoring data out of the control loop."""
from contextlib import contextmanager

import gymnasium as gym
import numpy as np

import arm
from .contracts import InvalidAction, PublicObs, StepResult, TaskSpec


def reset_fetch(env, seed, goal_xy=None):
    """Set only the horizontal task target at reset, before the first observation is logged."""
    obs, _ = env.reset(seed=seed)
    if goal_xy is None:
        return obs
    raw = env.unwrapped
    xy = np.asarray(goal_xy)
    center = (raw.initial_gripper_xpos + raw.target_offset)[:2]
    if (xy.shape != (2,) or xy.dtype.kind not in "iuf" or not np.isfinite(xy).all()
            or np.any(np.abs(xy - center) > raw.target_range)):
        raise ValueError("Expected two finite coordinates inside Fetch's goal sampling range")
    raw.goal[:2] = xy
    # Fetch computes reward, is_success and desired_goal from this same simulator goal.
    return raw._get_obs()


def public_obs(obs, step):
    state = obs["observation"]
    block, goal = obs["achieved_goal"], obs["desired_goal"]
    if state.shape != (25,) or block.shape != (3,) or goal.shape != (3,):
        raise ValueError("Unexpected Fetch observation shape")
    if not all(np.isfinite(v).all() for v in (state[:3], state[9:11], block, goal)):
        raise ValueError("Non-finite public observation")
    return PublicObs(step, tuple(state[:3].tolist()), tuple(block.tolist()),
                     tuple(state[9:11].tolist()), tuple(goal.tolist()))


def checked_action(proposal):
    """Check before casting so float32 rounding cannot hide an out-of-range value."""
    try:
        values = np.asarray(proposal)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidAction("Expected four numeric controls") from exc
    if values.shape != (4,) or values.dtype.kind not in "iuf":
        raise InvalidAction("Expected four numeric controls")
    if not np.isfinite(values).all() or (values < -1).any() or (values > 1).any():
        raise InvalidAction("Expected finite controls in [-1, 1]")
    return values.tolist(), values.astype(np.float32)


@contextmanager
def open_fetch(task, seed, *, events=None, drop_step=None, miss=None, max_steps=50, max_retries=0,
               goal_xy=None):
    """Reset once. Closing also invalidates any saved step callback."""
    if task not in arm.SEEDS:
        raise ValueError(f"Unknown task {task!r}")
    if max_steps not in (50, 80) or max_retries not in (0, 1):
        raise ValueError("Expected 50 or 80 steps and at most one retry")
    if miss not in (None, "first", "always") or (miss and drop_step is not None):
        raise ValueError("Select one fault fixture")
    if drop_step is not None and drop_step not in range(22, 35):
        raise ValueError("Expected a Carry step from 22 to 34")
    with gym.make(arm.ENV_ID, render_mode=None, max_episode_steps=max_steps) as env:
        episode = _Episode(env, task, seed, events, drop_step, miss, max_retries, goal_xy)
        try:
            yield episode
        finally:
            episode._env = None


class _Episode:
    def __init__(self, env, task, seed, events, drop_step, miss, max_retries, goal_xy):
        self._env = env
        self._drop_step = drop_step
        self._miss = miss
        self._pick_count = 0
        self._ended = False
        self._events = events
        self._seed = seed
        obs = reset_fetch(env, seed, goal_xy)
        self._custom_goal = goal_xy is not None
        self._obs = public_obs(obs, 0)
        self.spec = TaskSpec(task, self._obs.goal_xyz_m, self._obs.block_xyz_m[2],
                             env.spec.max_episode_steps, max_retries)
        raw = env.unwrapped
        self._dt, self._substeps = raw.dt, raw.n_substeps
        self._trace = [arm.sample(raw, obs, 0, "reset")]

    @property
    def observation(self):
        return self._obs

    def step(self, stage, proposal, *, target_id=None):
        if self._env is None or self._ended:
            raise RuntimeError("Episode ended")
        if self._obs.step >= self.spec.max_steps:
            raise RuntimeError("Step budget exhausted")

        before = self._obs.step
        try:
            requested, action = checked_action(proposal)
        except InvalidAction as exc:
            if self._events is not None:
                self._events.append(dict(before_step=before, stage=stage, step=None,
                                         rejected_proposal=repr(proposal),
                                         applied_action=None, error=str(exc)))
            raise

        # Test fixture below the controller. Preserve the requested action for audit.
        if stage == "approach" and self._trace[-1]["stage"] != "approach":
            self._pick_count += 1
        force_open = self._miss == "always" or (self._miss == "first" and self._pick_count == 1)
        if ((stage == "carry" and before + 1 == self._drop_step)
                or (stage in ("grasp", "lift") and force_open)):
            action[3] = 1.

        # A failed step or malformed observation must never reuse the old snapshot.
        self._ended = True
        obs, reward, ended, cut, info = self._env.step(action)
        self._trace.append(arm.sample(self._env.unwrapped, obs, before + 1, stage,
                                      action, info, reward, ended, cut))
        if target_id is not None:
            self._trace[-1]["target_id"] = target_id
        self._obs = public_obs(obs, before + 1)
        if self._events is not None:
            self._events.append(dict(before_step=before, stage=stage, step=self._obs.step,
                                     requested_action=requested, applied_action=action.tolist()))
            if target_id is not None:
                self._events[-1]["target_id"] = target_id
        self._ended = bool(ended or cut)
        return StepResult(self._obs, bool(ended), bool(cut))

    def result(self, reason):
        """Only the offline scorer and replay receive the full trace."""
        if self._env is not None:
            raise RuntimeError("Close the episode before scoring")
        summary = arm.evaluate(self.spec.task, self._trace, reason)
        summary.update(seed=self._seed, max_steps=self.spec.max_steps,
                       dt=self._dt, substeps=self._substeps)
        if self._custom_goal:
            summary["goal_xy_m"] = list(self.spec.goal_xyz_m[:2])
        return summary, self._trace
