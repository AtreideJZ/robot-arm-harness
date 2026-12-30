"""Checks consume public observations and planned stages, never fault labels."""
from dataclasses import asdict, dataclass
from math import dist, isfinite

from .contracts import PublicObs, TaskSpec

LIFT_MIN_M = .08


@dataclass(frozen=True, slots=True)
class Limits:
    lift_m: float = LIFT_MIN_M
    empty_m: float = .01
    drift_warning_m: float = .01
    drift_with_aperture_m: float = .02
    drift_alone_m: float = .05
    aperture_change_m: float = .015
    release_error_m: float = .025
    retry_radius_m: float = .05


@dataclass(frozen=True, slots=True)
class Check:
    attempt_id: int
    step: int
    stage: str
    verdict: str
    reason: str
    anchor_step: int | None = None
    block_rise_m: float | None = None
    hand_rise_m: float | None = None
    drift_m: float | None = None
    aperture_change_m: float | None = None
    goal_error_m: float | None = None


def offset(obs):
    return tuple(b - g for b, g in zip(obs.block_xyz_m, obs.grip_xyz_m, strict=True))


class Monitor:
    """Measure following relative to the last confirmed lift. One per attempt."""

    def __init__(self, spec: TaskSpec, attempt_id=1, limits=Limits(), *, start_step=0):
        self.spec, self.attempt_id, self.limits = spec, attempt_id, limits
        self.last_step = start_step - 1
        self.grasp = self.anchor = None
        self.uncertain = self.lost = False

    def observe(self, stage: str, obs: PublicObs | None, *, lift_complete=False) -> Check:
        expected = self.last_step + 1
        if obs is None or obs.step != expected or not all(map(isfinite, (
                *obs.block_xyz_m, *obs.grip_xyz_m, *obs.finger_joints, *obs.goal_xyz_m))):
            self.uncertain = True
            self.grasp = self.anchor = None
            return Check(self.attempt_id, expected, stage, "unknown", "missing_or_stale_sample")
        self.last_step = obs.step
        rise = obs.block_xyz_m[2] - self.spec.reference_z_m
        error = dist(obs.block_xyz_m, self.spec.goal_xyz_m)

        def result(verdict, reason, **measurements):
            return Check(self.attempt_id, obs.step, stage, verdict, reason,
                         block_rise_m=rise, goal_error_m=error, **measurements)

        if stage == "grasp":
            self.grasp = obs
        if stage == "lift" and lift_complete:
            if self.grasp is None or self.uncertain:
                return result("unknown", "incomplete_lift_window")
            hand = obs.grip_xyz_m[2] - self.grasp.grip_xyz_m[2]
            drift = dist(offset(obs), offset(self.grasp))
            data = dict(anchor_step=self.grasp.step, hand_rise_m=hand, drift_m=drift)
            if hand < self.limits.lift_m:
                return result("unknown", "hand_did_not_rise", **data)
            if abs(rise) <= self.limits.empty_m:
                return result("empty", "block_stayed_down", **data)
            if rise < self.limits.lift_m or drift >= self.limits.drift_warning_m:
                return result("unknown", "inconsistent_lift", **data)
            self.anchor = obs
            return result("held", "lift_followed", **data)

        if stage in ("release", "retract"):
            self.anchor = None
            return result("release_expected", "planned_release")
        if stage not in ("carry", "lower", "hold"):
            return result("unknown", "awaiting_lift")
        if self.anchor is None:
            return result("unknown", "missing_lift_anchor")

        # Keep a fixed reference so a slow slip cannot reset the comparison each frame.
        drift = dist(offset(obs), offset(self.anchor))
        opening = sum(obs.finger_joints) - sum(self.anchor.finger_joints)
        data = dict(anchor_step=self.anchor.step, drift_m=drift, aperture_change_m=opening)
        if self.lost:
            return result("lost", "loss_latched", **data)
        # A partial slip can settle after a brief opening. Require corroboration
        # for modest drift, or a whole block width of displacement on its own.
        aperture_changed = abs(opening) >= self.limits.aperture_change_m
        if drift >= self.limits.drift_alone_m or (
                drift >= self.limits.drift_with_aperture_m and aperture_changed):
            self.lost = True
            return result("lost", "relative_motion_lost", **data)
        if aperture_changed:
            self.uncertain = True
            return result("unknown", "aperture_changed", **data)
        if drift >= self.limits.drift_warning_m:
            self.uncertain = True
            return result("unknown", "possible_slip", **data)
        if self.uncertain:
            return result("unknown", "needs_new_lift", **data)
        return result("held", "following", **data)


@dataclass(frozen=True, slots=True)
class Intent:
    stage: str
    based_on_step: int
    attempt_id: int
    plan_version: int


@dataclass(frozen=True, slots=True)
class Advice:
    allow: bool
    reason: str


class Gate:
    """Review one proposed stage against current evidence, without executing it."""

    def __init__(self, spec: TaskSpec, attempt_id=1, limits=Limits()):
        self.spec, self.attempt_id, self.limits = spec, attempt_id, limits
        self.version = 0
        self.revoked = False

    def new_plan(self):
        self.version += 1
        self.revoked = False
        return self.version

    def revoke(self):
        """Block the current version immediately, including while awaiting a replacement."""
        self.revoked = True

    def review_retry(self, check: Check, initial: PublicObs, obs: PublicObs,
                     required_steps: int) -> Advice:
        """Only an observed empty lift can authorize a fresh Pick."""
        if self.spec.max_retries == 0:
            return Advice(False, "retry_disabled")
        if self.attempt_id != 1:
            return Advice(False, "retry_exhausted")
        if check is None or check.attempt_id != self.attempt_id or check.step != obs.step:
            return Advice(False, "stale_evidence")
        if (check.stage != "lift" or check.verdict != "empty" or check.anchor_step is None
                or not 0 < check.anchor_step < obs.step or check.hand_rise_m is None
                or not check.hand_rise_m >= self.limits.lift_m):
            return Advice(False, "retry_unconfirmed")
        if obs.goal_xyz_m != self.spec.goal_xyz_m:
            return Advice(False, "goal_changed")
        if not (abs(obs.block_xyz_m[2] - self.spec.reference_z_m) <= self.limits.empty_m
                and dist(initial.block_xyz_m[:2], obs.block_xyz_m[:2]) <= self.limits.retry_radius_m
                and obs.grip_xyz_m[2] - obs.block_xyz_m[2] >= self.limits.lift_m):
            return Advice(False, "retry_pose_unsafe")
        # The final environment step triggers TimeLimit, even if a skill finishes on it.
        if self.spec.max_steps - obs.step <= required_steps:
            return Advice(False, "retry_budget_insufficient")
        return Advice(True, "retry_empty")

    def review(self, intent: Intent, check: Check | None, current_step: int) -> Advice:
        if self.revoked:
            return Advice(False, "stale_plan")
        return self.preview(intent, check, current_step)

    def preview(self, intent: Intent, check: Check | None, current_step: int) -> Advice:
        """Preflight for a new skill. Execution still requires review of a live version."""
        if intent.plan_version != self.version or intent.attempt_id != self.attempt_id:
            return Advice(False, "stale_plan")
        if (check is None or check.attempt_id != self.attempt_id or
                check.step != current_step or intent.based_on_step != current_step):
            return Advice(False, "stale_evidence")
        if current_step >= self.spec.max_steps:
            return Advice(False, "budget_exhausted")
        if check.reason == "missing_or_stale_sample":
            return Advice(False, check.reason)
        stage = intent.stage
        if stage in ("lower", "release", "retract") and self.spec.task != "place":
            return Advice(False, "not_table_task")
        if stage == "hold" and self.spec.task != "hold":
            return Advice(False, "not_air_task")
        if stage in ("approach", "descend", "grasp", "lift"):
            return Advice(True, "acquiring")
        if stage == "retract" or (stage == "release" and check.stage == "release"):
            return Advice(check.verdict == "release_expected", "release_sequence")
        if stage not in ("carry", "lower", "hold", "release"):
            return Advice(False, "unknown_stage")
        if check.verdict != "held":
            return Advice(False, check.reason)
        if stage == "release" and (check.stage != "lower" or check.goal_error_m is None or
                                   not check.goal_error_m <= self.limits.release_error_m):
            return Advice(False, "release_not_aligned")
        return Advice(True, "fresh_hold")


class Checks:
    """Keep one row per observation, including a blocked action or a retry boundary."""

    def __init__(self, spec, initial, rows, attempt_id=1, *, enforce=False):
        self.initial = initial
        self.enforce = enforce
        self.retry_source = None
        self.monitor = Monitor(spec, attempt_id)
        self.gate = Gate(spec, attempt_id)
        self.check = self.monitor.observe("reset", initial)
        self.rows = rows

    def restart(self, obs, attempt_id):
        self.retry_source = asdict(self.check)
        self.gate.attempt_id = attempt_id
        self.monitor = Monitor(self.gate.spec, attempt_id, self.gate.limits, start_step=obs.step)
        self.check = self.monitor.observe("restart", obs)

    def before(self, intent, current_step):
        advice = self.gate.review(intent, self.check, current_step)
        self.rows.append(dict(env_step=current_step, monitor=asdict(self.check),
                              intent=asdict(intent), gate=asdict(advice),
                              executed_step=None, executed_stage=None))
        if self.retry_source is not None:
            self.rows[-1]["retry_source"] = self.retry_source
            self.retry_source = None
        return advice

    def after(self, stage, obs, *, lift_complete):
        self.rows[-1].update(executed_step=obs.step, executed_stage=stage)
        self.check = self.monitor.observe(stage, obs, lift_complete=lift_complete)

    def finish(self, reason):
        # In a failed lift the old scheduler already stopped. Mark the Carry as hypothetical.
        if reason == "lift_not_confirmed":
            self.before(Intent("carry", self.check.step, self.check.attempt_id,
                               self.gate.new_plan()), self.check.step)
            self.rows[-1]["hypothetical"] = True
        elif not self.rows or self.rows[-1]["executed_step"] is not None:
            self.rows.append(dict(env_step=self.check.step, monitor=asdict(self.check),
                                  intent=None, gate=None, executed_step=None, executed_stage=None))
        self.rows[-1]["scheduler_stop"] = reason
