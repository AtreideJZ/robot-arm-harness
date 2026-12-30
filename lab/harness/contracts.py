"""Immutable values shared with the controller. Positions are in metres."""
from dataclasses import dataclass

XYZ = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class TaskSpec:
    task: str
    goal_xyz_m: XYZ
    reference_z_m: float
    max_steps: int
    max_retries: int = 0


@dataclass(frozen=True, slots=True)
class PublicObs:
    step: int
    grip_xyz_m: XYZ
    block_xyz_m: XYZ
    finger_joints: tuple[float, float]
    goal_xyz_m: XYZ


@dataclass(frozen=True, slots=True)
class StepResult:
    obs: PublicObs
    terminated: bool
    truncated: bool


class InvalidAction(ValueError):
    """The proposal was rejected before advancing the environment."""
