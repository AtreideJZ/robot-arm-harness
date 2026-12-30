"""3.5.2 isolated Fetch experiments. Control changes only affect future physics ticks."""
from math import dist

import mujoco
import numpy as np

import arm
from cadence import encode, reason
from grade_holdout import public
from grade_lower import truth
from harness.checkpoints import OnlineCheckpointTask
from harness.contracts import TaskSpec
from harness.fetch import public_obs, reset_fetch
from harness.route_score import score_route
from harness.skills import Cursor
from lower_shadow import components
from lower_trials import fixtures, intervention

ARMS = ("keep","stop","close")
ORACLE = {"known_2":101,"known_4":102,"known_6":103,"known_8":104}
PRIMARY = "open_66"
CONDITIONS = {f["name"]:f for f in fixtures() if f["name"] in (
    "clean","x_minus","x_plus",PRIMARY,"pulse_64","weak_62","pulse_66","weak_66")}


def arms_for(name):
    return (*ARMS,"locked",*ORACLE) if name==PRIMARY else ARMS


class Detector:
    """Only the anchor, public readings and sampling clock. One alarm per attempt."""
    def __init__(self, anchor):
        if anchor.step != 21:
            raise ValueError("Requires the lift observation")
        self.anchor = anchor
        self.expected = 5
        self.alarm = None

    def read(self, tick, obs):
        if (tick != self.expected or tick > 120 or obs.step != 60+(tick+19)//20 or
                obs.goal_xyz_m != self.anchor.goal_xyz_m):
            raise ValueError("Stale sample or changed goal")
        self.expected += 5
        if self.alarm is None:
            why = reason("axes_grip",components(self.anchor,obs),obs,tick==120)
            if why:
                self.alarm = dict(tick=tick,reason=why)
                return True
        return False


def targets(raw):
    d = raw.data
    return dict(xyz=d.mocap_pos[0].tolist(),quat=d.mocap_quat[0].tolist(),
                grip=d.ctrl.tolist())


def respond(raw, mode, tick):
    """Update one actuator group, without advancing time, resetting pose or editing velocity."""
    if mode not in ("stop","close","locked",*ORACLE) or not 0 < tick < 120 or tick%20==0:
        raise ValueError("Expected a mid-command response")
    d = raw.data
    before = targets(raw)
    state = (d.time,d.qpos.copy(),d.qvel.copy())
    if mode=="stop":
        # Zero translation relative to the current welded wrist as in Fetch. Preserve
        # the original orientation target and finger target exactly.
        raw._utils.reset_mocap2body_xpos(raw.model,d)
        d.mocap_quat[0] = before["quat"]
    elif mode!="locked":
        # Same relative actuator command as Fetch grip -1, keeping the wrist unchanged.
        raw._utils.ctrl_set_action(raw.model,d,np.r_[np.zeros(7),-1.,-1.])
    after = targets(raw)
    if (d.time != state[0] or not np.array_equal(d.qpos,state[1])
            or not np.array_equal(d.qvel,state[2]) or after["quat"] != before["quat"]
            or (mode=="stop" and before["grip"]!=after["grip"])
            or (mode!="stop" and before["xyz"]!=after["xyz"])
            or (mode=="locked" and before!=after)
            or (mode not in ("stop","locked") and max(after["grip"])>=0)):
        raise ValueError("Unintended state or control change")
    return dict(tick=tick,first_affected_tick=tick+1,request="stop" if mode=="stop" else "close",
                applied=mode!="locked",before=before,after=after)


def task(active):
    t = active["trace"][0]
    return OnlineCheckpointTask.from_task(TaskSpec("place",tuple(t["goal"]),t["block"][2],80))


def rollout(env, layout, active, name, mode, capture=None):
    """Replay the signed prefix, then use the original feedback Place for all 15 steps."""
    if mode not in arms_for(name):
        raise ValueError("Invalid response")
    raw = env.unwrapped
    obs = reset_fetch(env,layout["seed"],layout["goal_xy"])
    if (raw.n_substeps!=20 or abs(raw.model.opt.timestep-.002)>1e-12
            or raw.model.nmocap!=1 or raw.model.nu!=2 or raw.block_gripper):
        raise ValueError("Unexpected Fetch model or clock")
    prefix = active["trace"][:61]
    if len(prefix)!=61 or not np.array_equal(obs["observation"],prefix[0]["observation"]):
        raise ValueError("Changed reset or missing prefix")
    for row in prefix[1:]:
        raw._set_action(np.asarray(row["action"],np.float32))
        mujoco.mj_step(raw.model,raw.data,nstep=20)
        raw._step_callback()
        obs = raw._get_obs()
        if not np.array_equal(obs["observation"],row["observation"]) or not np.array_equal(
                obs["desired_goal"],row["goal"]):
            raise ValueError("Prefix diverged")
    detector = Detector(public(prefix[21]))
    cursor = Cursor.start("Place",task(active),public(prefix[60]))
    readings, steps, commands = [], [], []
    changes = None
    ticks = dict(fingers=[],table=[],width=[],z=[])
    if capture:
        capture(0)
    for step in range(61,76):
        requested = cursor.propose(public_obs(obs,step-1))
        commands.append(requested.tolist())
        applied = intervention(requested,CONDITIONS[name],step)
        raw._set_action(applied)
        if step <= 69:
            for sub in range(1,21):
                tick = (step-61)*20+sub
                mujoco.mj_step(raw.model,raw.data)
                now = raw._get_obs()
                fire = False
                if tick<=120 and tick%5==0:
                    sample = public_obs(now,step)
                    readings.append(encode(tick,sample))
                    fire = detector.read(tick,sample)
                # Known-onset diagnostics are separate, never used to time an online response.
                if mode in ORACLE:
                    fire = tick==ORACLE[mode]
                if fire and mode!="keep" and sub<20:
                    if changes is not None:
                        raise ValueError("Duplicate response")
                    changes = respond(raw,mode,tick)
                pair = arm.contacts(raw)
                ticks["fingers"].append(pair["fingers"])
                ticks["table"].append(pair["table"])
                ticks["width"].append(float(sum(now["observation"][9:11])))
                ticks["z"].append(float(now["achieved_goal"][2]))
                if capture:
                    capture(tick)
        else:
            mujoco.mj_step(raw.model,raw.data,nstep=20)
        raw._step_callback()
        obs = raw._get_obs()
        info = {"is_success":raw._is_success(obs["achieved_goal"],raw.goal)}
        reward = raw.compute_reward(obs["achieved_goal"],raw.goal,info)
        if (raw.compute_terminated(obs["achieved_goal"],raw.goal,info)
                or raw.compute_truncated(obs["achieved_goal"],raw.goal,info)):
            raise ValueError("Unexpected early termination")
        steps.append(arm.sample(raw,obs,step,cursor.move.stage,applied,info,reward))
        cursor = cursor.advance(public_obs(obs,step))
    if cursor or detector.expected!=125:
        raise ValueError("Incomplete placement")
    return dict(trace=steps,commands=commands,ticks=ticks,stream=readings,
                alarm=detector.alarm,response=changes)


def assess(active, trial):
    """All contact evidence stays here, outside the detector and response logic."""
    trace = active["trace"][:61]+trial["trace"]
    order = active["result"]["route"]["order"]
    result = score_route(task(active),order,trace,arm.evaluate("place",trace,"plan_complete"))
    ticks = trial["ticks"]
    label = truth({k:ticks[k][:120] for k in ("fingers","table")},result["success"])
    fingers = ticks["fingers"]
    first_table = next((i for i,x in enumerate(ticks["table"],1) if x),None)
    stable = fingers[115:120]==[2]*5 and not any(ticks["table"][115:120])
    intact = fingers[:120]==[2]*120
    contact_loss = next((i for i,x in enumerate(fingers[:120],1) if x==0),None)
    no_early = label["table_tick"] is None
    aligned = dist(trace[66]["block"],trace[66]["goal"])<=.025
    released = (all(r["action"][3]==1. for r in trace[67:70]) and
                fingers[175:180]==[0]*5 and trace[69]["table"])
    controlled = no_early and stable and aligned and released and result["success"]
    return dict(placed=result["success"],final_error_mm=result["final_error_m"]*1000,
                truth=label,first_zero_tick=contact_loss,first_table_tick=first_table,
                early_table=not no_early,stable_before_release=stable,continuous_dual=intact,
                aligned=aligned,released=released,controlled=controlled,
                recovered=bool(contact_loss and no_early and stable),
                width_at_release_mm=ticks["width"][119]*1000)
