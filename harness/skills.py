"""Build just the selected skill. Only the scheduler may submit its proposals."""
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

import arm
from .checkpoints import CheckpointTask, transport_height
from .contracts import PublicObs, TaskSpec, XYZ

Skill = Literal["Pick", "Carry", "CarryTo", "Place", "Hold"]

STEPS = {"approach": 6, "descend": 5, "grasp": 3, "lift": 7, "carry": 13,
         "lower": 6, "release": 3, "retract": 6, "hold": 5}


def recovery_steps(task: str) -> int:
    finish = ("lower", "release", "retract") if task == "place" else ("hold",)
    return sum(STEPS[s] for s in ("approach", "descend", "grasp", "lift", "carry", *finish))


def validate_start(spec: TaskSpec, obs: PublicObs):
    """Same initial geometry limits as arm.plan, checked only at reset."""
    if spec.task not in ("place", "hold"):
        raise ValueError(f"Unknown task {spec.task!r}")
    if obs.step != 0 or spec.goal_xyz_m != obs.goal_xyz_m or spec.reference_z_m != obs.block_xyz_m[2]:
        raise ValueError("Task must match the reset observation")
    delta = np.subtract(spec.goal_xyz_m, obs.block_xyz_m)
    if np.linalg.norm(delta[:2]) < .10:
        raise ValueError("水平距离不足 10 cm，请换一个 seed。")
    if spec.task == "place" and abs(delta[2]) > .001:
        raise ValueError("此 seed 的目标不在桌面。请换 seed 或用默认桌面用例。")
    if spec.task == "hold" and not .10 <= delta[2] <= .23:
        raise ValueError("此演示选用高于原位 10–23 cm 的目标，请换 seed。")


def moves_for(skill: Skill, spec: TaskSpec, obs: PublicObs, target=None) -> tuple[arm.Move, ...]:
    goal = np.asarray(spec.goal_xyz_m)
    height = transport_height(spec)
    if skill == "Pick":
        block = np.asarray(obs.block_xyz_m)
        return (
            arm.Move("approach", block + [0, 0, .104], True, STEPS["approach"]),
            arm.Move("descend", block - [0, 0, .005], True, STEPS["descend"]),
            arm.Move("grasp", block - [0, 0, .005], False, STEPS["grasp"]),
            arm.Move("lift", np.r_[block[:2], height], False, STEPS["lift"]),
        )
    if skill == "CarryTo" and isinstance(spec, CheckpointTask):
        return (arm.Move("carry", np.asarray(spec.target(target)), False, STEPS["carry"]),)
    if skill == "Carry" and not isinstance(spec, CheckpointTask):
        return (arm.Move("carry", np.r_[goal[:2], height], False, STEPS["carry"]),)
    if skill == "Place" and spec.task == "place":
        return (
            arm.Move("lower", goal + [0, 0, .006], False, STEPS["lower"]),
            arm.Move("release", goal + [0, 0, .006], True, STEPS["release"]),
            arm.Move("retract", goal + [0, 0, .118], True, STEPS["retract"]),
        )
    if skill == "Hold" and spec.task == "hold":
        return (arm.Move("hold", goal, False, STEPS["hold"]),)
    raise ValueError(f"{skill!r} is not a skill for {spec.task!r}")


@dataclass(frozen=True, slots=True)
class Cursor:
    skill: Skill
    moves: tuple[arm.Move, ...]
    start_xyz_m: XYZ
    move_index: int = 0
    offset: int = 0

    @classmethod
    def start(cls, skill: Skill, spec: TaskSpec, obs: PublicObs, target=None):
        return cls(skill, moves_for(skill, spec, obs, target), obs.grip_xyz_m)

    @property
    def move(self):
        return self.moves[self.move_index]

    def propose(self, obs: PublicObs):
        return arm.command(self.move, np.asarray(self.start_xyz_m),
                           np.asarray(obs.grip_xyz_m), self.offset)

    def advance(self, obs: PublicObs):
        """Advance only after execution. Re-anchor interpolation at each Move."""
        if self.offset + 1 < self.move.steps:
            return replace(self, offset=self.offset + 1)
        if self.move_index + 1 < len(self.moves):
            return replace(self, move_index=self.move_index + 1, offset=0,
                           start_xyz_m=obs.grip_xyz_m)
        return None
