"""Preserve gate stops before a scheduled pulse in the intention-to-test population."""
import gymnasium as gym
import arm
from blind_data import encode, require
from layer_trials import Pulse
from verify_plant import run
from verify_grade import audit_arm


def simulate(env, layout, fixture, mode):
    if not fixture:
        return run(env, layout, {}, mode)
    raw = env.unwrapped
    patch = Pulse(raw._utils, fixture["strength"])
    raw._utils = patch
    try:
        trial = run(env, layout, fixture, mode)
    finally:
        raw._utils = patch.utils
    if len(trial["events"]) < fixture["step"]:
        require(not patch.calls and trial["end"] == "gate_blocked" and not trial["success"],
                "Unexpected early termination")
        return trial
    require(len(patch.calls) == 1 and fixture["at"] > 0 and
            trial["events"][fixture["step"]-1]["applied"][fixture["at"]//2] == patch.calls[0]["applied"],
            "Injection not integrated")
    trial["pulse"] = patch.calls[0]
    return trial


def check(trial, base, fixture, mode):
    if len(base["events"]) < fixture.get("step", 0):
        require(len(trial["events"]) == len(base["events"]) and trial["end"] == "gate_blocked"
                and not trial["success"] and "pulse" not in trial, "Early stop changed")
        fixture = {}
    return audit_arm(trial, base, fixture, mode)


def worker(job):
    layout, requests = job
    with gym.make(arm.ENV_ID, render_mode=None) as env:
        runs = {name: {a: simulate(env, layout, f, a) for a in actions}
                for name, f, actions in requests}
    return encode(dict(seed=layout["seed"], runs=runs))
