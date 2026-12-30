"""Public waypoint geometry and online arrival evidence for the two-visit task."""
from dataclasses import dataclass
from math import dist

from .contracts import TaskSpec, XYZ

POINTS = (("A", (1.32, .63)), ("B", (1.27, .81)))
ORDERS = ("AB", "BA")
RADIUS_M = .025


def transport_height(spec: TaskSpec) -> float:
    return spec.reference_z_m + .128 if spec.task == "place" else spec.goal_xyz_m[2]


@dataclass(frozen=True, slots=True)
class CheckpointTask(TaskSpec):
    """The final Fetch goal stays fixed. The forced order is not a public observation."""
    checkpoints: tuple[tuple[str, XYZ], ...] = ()
    radius_m: float = RADIUS_M

    @classmethod
    def from_task(cls, spec):
        if spec.max_retries:
            raise ValueError("Checkpoint trials do not include retries")
        points = tuple((key, (*xy, transport_height(spec))) for key, xy in POINTS)
        return cls(spec.task, spec.goal_xyz_m, spec.reference_z_m, spec.max_steps, 0, points)

    def target(self, key: str) -> XYZ:
        if key == "goal":
            return (*self.goal_xyz_m[:2], transport_height(self))
        for name, position in self.checkpoints:
            if name == key:
                return position
        raise ValueError(f"Unregistered checkpoint {key!r}")


class OnlineCheckpointTask(CheckpointTask):
    """At reset reserve both visits. Only after lift may a planner name the first."""
    __slots__ = ()
    deferred = ("CarryTo(?)", "CarryTo(?)", "CarryTo(goal)")


@dataclass(frozen=True, slots=True)
class OrderUpdate:
    """Published after the first CarryTo plan, before any of its actions."""
    visit_last: str  # last of the two checkpoints, still before the final goal
    previous_plan: tuple[str, ...]
    withdrawn_version: int

    def __post_init__(self):
        if self.visit_last not in ("A", "B"):
            raise ValueError("Expected checkpoint A or B")


def remaining(visited):
    """A target counts only after scheduler confirmation at the end of a segment."""
    return tuple(key for key in ("A", "B", "goal") if key not in visited)


def token(target):
    return f"CarryTo({target})"


def arrival(spec, target, previous, current, attempt_id):
    """Review both final public samples, each with its own fresh Monitor output."""
    position = spec.target(target)
    samples = []
    for obs, check in (previous, current):
        held = (check.stage == "carry" and check.verdict == "held"
                and check.attempt_id == attempt_id and check.step == obs.step)
        samples.append(dict(step=obs.step, error_m=dist(obs.block_xyz_m, position), held=held))
    ok = (samples[0]["step"] + 1 == samples[1]["step"]
          and all(s["held"] and s["error_m"] <= spec.radius_m for s in samples))
    return dict(target=target, position_m=position, samples=samples, confirmed=ok)
