"""Read-only, phase-locked sampling of public Fetch state. Never issue an action."""
from math import dist, isfinite

from harness.checks import Limits
from harness.contracts import PublicObs
from lower_shadow import components, warning

INTERVALS = (40, 20, 10)
MODES = ("current", "axes_grip")
LIMITS = Limits()


def encode(tick, obs):
    return [tick, *obs.grip_xyz_m, *obs.block_xyz_m, *obs.finger_joints]


def samples(anchor, stream, interval):
    """Time is explicit. PublicObs.step names the containing command, not a new command."""
    if interval not in INTERVALS or anchor.step != 21 or len(stream) != 24:
        raise ValueError("Invalid monitoring window")
    for tick, row in zip(range(5,121,5), stream, strict=True):
        if (len(row) != 9 or row[0] != tick or not all(isfinite(x) for x in row)):
            raise ValueError("Missing, stale or invalid public sample")
        if (tick*2) % interval == 0:
            yield tick, PublicObs(60+(tick+19)//20, tuple(row[1:4]), tuple(row[4:7]),
                                  tuple(row[7:9]), anchor.goal_xyz_m)


def reason(mode, d, obs, final):
    # Evaluate only the FIRST alarm after a verified, held step 60. No simulated Gate
    # actions at substeps. Check release alignment only at the real step-66 boundary.
    moved = abs(d["opening"]) >= LIMITS.aperture_change_m
    if (d["total"] >= LIMITS.drift_alone_m or
            (d["total"] >= LIMITS.drift_with_aperture_m and moved)):
        return "relative_motion_lost"
    if moved:
        return "aperture_changed"
    if mode == "current":
        flag = "possible_slip" if d["total"] >= LIMITS.drift_warning_m else None
    else:
        flag = warning(mode, d)
    if flag:
        return flag
    if final and dist(obs.block_xyz_m, obs.goal_xyz_m) > LIMITS.release_error_m:
        return "release_not_aligned"
    return None


def observe(anchor, stream):
    alarms = {}
    for interval in INTERVALS:
        first = {k:None for k in MODES}
        for tick, obs in samples(anchor, stream, interval):
            d = components(anchor, obs)
            for mode in MODES:
                if first[mode] is None:
                    why = reason(mode, d, obs, tick == 120)
                    if why:
                        first[mode] = dict(tick=tick, reason=why)
        alarms[str(interval)] = first
    return alarms


def verify_baseline(alarms, shadow):
    for mode in MODES:
        baseline = shadow["first"][mode]
        expected = None if not baseline else dict(tick=(baseline["step"]-60)*20,
                                                 reason=baseline["reason"])
        if alarms["40"][mode] != expected:
            raise ValueError("40 ms alarm differs from original lower observer")
        prev = None
        for interval in INTERVALS:
            event = alarms[str(interval)][mode]
            if prev and (not event or event["tick"] > prev["tick"]):
                raise ValueError("Nested sampling lost an existing alarm")
            prev = event
