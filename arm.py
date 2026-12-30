"""Small, observable Fetch pick-and-place controller. SI units throughout."""
from dataclasses import dataclass

import gymnasium as gym
import gymnasium_robotics as robotics
import numpy as np

gym.register_envs(robotics)
ENV_ID = "FetchPickAndPlace-v4"
SEEDS = {"place": 0, "hold": 3}
TITLES = {"place": "抓取与放置", "hold": "悬空持稳"}
STAGES = {
    "approach": "对准", "descend": "下降", "grasp": "合爪",
    "lift": "提起", "carry": "搬运", "lower": "落位",
    "release": "松爪", "retract": "撤手", "hold": "持稳",
}


@dataclass(frozen=True)
class Move:
    stage: str
    target: np.ndarray
    open_gripper: bool
    steps: int


def plan(task, initial):
    """Use only the goal and the observed object pose. Do not move the object by fiat."""
    block = initial["achieved_goal"].copy()
    goal = initial["desired_goal"].copy()
    dz = goal[2] - block[2]
    if np.linalg.norm((goal - block)[:2]) < .10:
        raise ValueError("水平距离不足 10 cm，请换一个 seed。")
    if task == "place" and abs(dz) > .001:
        raise ValueError("此 seed 的目标不在桌面。请换 seed 或用默认桌面用例。")
    if task == "hold" and not .10 <= dz <= .23:
        raise ValueError("此演示选用高于原位 10–23 cm 的目标，请换 seed。")
    height = block[2] + .128 if task == "place" else goal[2]
    moves = [
        Move("approach", block + [0, 0, .104], True, 6),
        Move("descend", block - [0, 0, .005], True, 5),
        Move("grasp", block - [0, 0, .005], False, 3),
        Move("lift", np.r_[block[:2], height], False, 7),
        Move("carry", np.r_[goal[:2], height], False, 13),
    ]
    if task == "place":
        moves.extend([
            Move("lower", goal + [0, 0, .006], False, 6),
            Move("release", goal + [0, 0, .006], True, 3),
            Move("retract", goal + [0, 0, .118], True, 6),
        ])
    else:
        moves.append(Move("hold", goal, False, 5))
    return moves


def command(move, start, current, index):
    # Smooth acceleration/deceleration, with a final settling step at each endpoint.
    t = min((index + 1) / (move.steps - 1), 1.0)
    waypoint = start + (move.target - start) * (t * t * (3 - 2 * t))
    xyz = np.clip(26 * (waypoint - current), -.97, .97)
    return np.r_[xyz, 1. if move.open_gripper else -1.].astype(np.float32)


def contacts(raw):
    """Scoring and replay only. Contact labels are not policy inputs."""
    model = raw.model
    obj = model.geom("object0").id
    others = set()
    for contact in raw.data.contact:
        a, b = map(int, contact.geom)
        if obj in (a, b):
            others.add(b if a == obj else a)
    sides = [model.geom(f"robot0:{s}_gripper_finger_link").id for s in ("l", "r")]
    return {"fingers": sum(i in others for i in sides),
            "table": any(model.geom_bodyid[i] == model.body("table0").id for i in others)}


def sample(raw, obs, index, stage, action=None, info=None, reward=None, ended=False, cut=False):
    state = obs["observation"]
    block, goal = obs["achieved_goal"], obs["desired_goal"]
    return dict(step=index, time_s=index * raw.dt, stage=stage,
                action=action.tolist() if action is not None else None,
                observation=state.tolist(), grip=state[:3].tolist(),
                block=block.tolist(), goal=goal.tolist(),
                error_m=float(np.linalg.norm(block - goal)), **contacts(raw),
                reward=float(reward) if reward is not None else None,
                is_success=bool(info["is_success"]) if info is not None else None,
                terminated=bool(ended), truncated=bool(cut))


def evaluate(task, trace, reason):
    """Score the actual physical sequence, independent of the controller's exit."""
    start, last = trace[0], trace[-1]
    z0 = start["block"][2]
    carry = [r for r in trace if r["stage"] == "carry"]
    tail = trace[-3:]
    max_height = max(r["block"][2] - z0 for r in trace)
    checks = {
        "lifted": any(r["stage"] == "lift" and r["block"][2] - z0 >= .08
                      and r["fingers"] == 2 and not r["table"] for r in trace),
        "transported": bool(carry) and all(r["fingers"] == 2 and not r["table"]
                                           for r in carry) and
                       float(np.linalg.norm(np.subtract(carry[-1]["block"][:2],
                                                        start["block"][:2]))) >= .09,
        "goal_last_3": len(tail) == 3 and all(r["is_success"] is True for r in tail),
        "stable_last_3": len(tail) == 3 and all(
            np.linalg.norm(np.subtract(r["block"], last["block"])) < .003 for r in tail),
        "finished": reason == "plan_complete",
    }
    if task == "place":
        checks["released_and_clear"] = (
            all(r["stage"] == "retract" and r["fingers"] == 0 and r["table"] for r in tail)
            and last["grip"][2] - last["block"][2] >= .08)
    else:
        checks["held_in_air"] = all(r["stage"] == "hold" and r["fingers"] == 2
                                    and not r["table"] for r in tail)
    checks = {k: bool(v) for k, v in checks.items()}
    return dict(task=task, success=all(checks.values()), checks=checks, end_reason=reason,
                steps=last["step"], sim_seconds=last["time_s"], max_lift_m=max_height,
                actual_horizontal_m=float(np.linalg.norm(np.subtract(last["block"][:2],
                                                                      start["block"][:2]))),
                final_error_m=last["error_m"], final_block=last["block"], goal=last["goal"])


def run(task, seed):
    env = gym.make(ENV_ID, render_mode=None)
    try:
        obs, _ = env.reset(seed=seed)
        raw = env.unwrapped
        moves = plan(task, obs)
        trace = [sample(raw, obs, 0, "reset")]
        reason = "plan_complete"
        for move in moves:
            start = obs["observation"][:3].copy()
            for i in range(move.steps):
                action = command(move, start, obs["observation"][:3], i)
                obs, reward, terminated, truncated, info = env.step(action)
                trace.append(sample(raw, obs, len(trace), move.stage, action,
                                    info, reward, terminated, truncated))
                if terminated or truncated:
                    reason = "terminated" if terminated else "truncated"
                    break
            if reason != "plan_complete":
                break
            # Only public observations gate the transition to transport.
            if move.stage == "lift" and obs["achieved_goal"][2] - trace[0]["block"][2] < .08:
                reason = "lift_not_confirmed"
                break
        result = evaluate(task, trace, reason)
        result.update(seed=seed, max_steps=env.spec.max_episode_steps,
                      dt=raw.dt, substeps=raw.n_substeps)
        return result, trace
    finally:
        env.close()
