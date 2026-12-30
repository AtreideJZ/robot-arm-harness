"""Isolated actuator boundary for the live scheduler. No production entry point is patched."""
from dataclasses import replace
from math import dist
import json

import mujoco
import numpy as np

import arm
from command_guard import CommandGuard
from harness.checkpoints import OnlineCheckpointTask, ORDERS
from harness.checks import Checks
from harness.contracts import StepResult, TaskSpec
from harness.dispatch import Planning
from harness.fetch import public_obs, reset_fetch
from harness.loop import execute
from harness.planner import GlobalPlanner
from harness.route_score import score_route
from interrupt import Detector

# Faults live outside the command checker. An empty fixture leaves the path untouched.
FIXTURES = {
    "clean": {},
    "before_open": dict(step=66, before=1.),
    "before_soft": dict(step=62, before=.006),
    "before_release": dict(step=67, before=-1.),
    "after_open": dict(step=66, actuator=1.),
    "slide": dict(step=66, friction=.01),
    "slick": dict(step=61, friction=.01),
    "push": dict(step=61, push=200.),
    "shed": dict(step=61, friction=.01, push=200.),
}
MODES = ("shadow","enforce")


def advance(raw, sent, disturbance, step, ticks, detector, capture):
    """Only the plant adapter sees disturbances, contacts and post-guard actuator readback."""
    m,d = raw.model,raw.data
    raw._set_action(np.asarray(sent,np.float32))
    driver = d.ctrl.tolist()
    if "actuator" in disturbance:
        raw._utils.ctrl_set_action(m,d,np.r_[np.zeros(7),[disturbance["actuator"]]*2])
    latched = d.ctrl.tolist()
    if not 61<=step<=69:
        if disturbance:
            raise ValueError("Fault outside placement")
        mujoco.mj_step(m,d,nstep=20)
    else:
        ids = [m.geom(k).id for k in ("robot0:l_gripper_finger_link",
                                       "robot0:r_gripper_finger_link","object0")]
        obj = m.body("object0").id
        original = m.geom_friction[ids].copy()
        force = d.xfrc_applied[obj].copy()
        if not np.array_equal(original[:,0],np.ones(3)) or np.any(force):
            raise ValueError("Unexpected initial surface or force")
        try:
            if "friction" in disturbance:
                m.geom_friction[ids] = original*disturbance["friction"]
            if "push" in disturbance:
                d.xfrc_applied[obj,0] = disturbance["push"]
            for j in range(1,21):
                mujoco.mj_step(m,d)
                tick=(step-61)*20+j
                reading=raw._get_obs()
                if tick<=120 and tick%5==0:
                    detector.read(tick,public_obs(reading,step))
                if not np.array_equal(d.ctrl,latched):
                    raise ValueError("Unrecorded actuator target change")
                pair=arm.contacts(raw)
                ticks["fingers"].append(pair["fingers"])
                ticks["table"].append(pair["table"])
                ticks["offset_z"].append(float(reading["observation"][8]))
                ticks["width"].append(float(sum(reading["observation"][9:11])))
                if capture:
                    capture(tick)
        finally:
            m.geom_friction[ids] = original
            d.xfrc_applied[obj] = force
    raw._step_callback()
    return driver,latched


def run(env, layout, name, mode, capture=None):
    raw=env.unwrapped
    root=reset_fetch(env,layout["seed"],layout["goal_xy"])
    if (raw.n_substeps!=20 or abs(raw.model.opt.timestep-.002)>1e-12 or raw.model.nu!=2
            or raw.block_gripper or raw.model.npair or root["desired_goal"].tolist()!=layout["goal_xyz"]
            or root["achieved_goal"][:2].tolist()!=layout["reset_xy"]):
        raise ValueError("Unexpected Fetch setup")
    initial=public_obs(root,0)
    spec=OnlineCheckpointTask.from_task(TaskSpec("place",initial.goal_xyz_m,initial.block_xyz_m[2],80))
    checks=Checks(spec,initial,[],enforce=True)
    guard=CommandGuard(checks,mode)
    planned=Planning(GlobalPlanner())
    fixture=FIXTURES[name]
    trace=[arm.sample(raw,root,0,"reset")]
    events,decisions=[],[]
    ticks=dict(fingers=[],table=[],offset_z=[],width=[])
    detector=None

    def dispatch(stage, proposal, *, target_id=None):
        nonlocal detector
        index=len(trace)
        reference=guard.bind(stage,index-1,proposal,target_id)
        # A transport buffer can change after the controller has issued its command.
        buffer=list(reference.controls)
        fault=fixture if fixture.get("step")==index else {}
        if "before" in fault:
            buffer[3]=fault["before"]
        sent,log=guard.resolve(replace(reference,controls=tuple(buffer)),index-1)
        driver,latched=advance(raw,sent,fault,index,ticks,detector,capture)
        events.append(dict(**log,driver=driver,latched=latched))
        obs=raw._get_obs()
        info={"is_success":raw._is_success(obs["achieved_goal"],raw.goal)}
        ended=raw.compute_terminated(obs["achieved_goal"],raw.goal,info)
        cut=raw.compute_truncated(obs["achieved_goal"],raw.goal,info) or index>=spec.max_steps
        reward=raw.compute_reward(obs["achieved_goal"],raw.goal,info)
        row=arm.sample(raw,obs,index,stage,np.asarray(sent,np.float32),info,reward,ended,cut)
        if target_id is not None:
            row["target_id"]=target_id
        trace.append(row)
        outcome=public_obs(obs,index)
        if index==21:
            detector=Detector(outcome)
        if capture and index==60:
            capture(0)
        return StepResult(outcome,bool(ended),bool(cut))

    end=execute(spec,initial,dispatch,checks=checks,planning=planned,decisions=decisions)
    checks.finish(end)
    first=next((r["target_id"] for r in decisions if r["next_skill"]=="CarryTo"),None)
    order=next((s for s in ORDERS if s[0]==first),None)
    score=score_route(spec,order,trace,arm.evaluate("place",trace,end))
    if end not in ("plan_complete","gate_blocked") or order is None:
        raise ValueError(f"Unexpected exit: {end}")
    return dict(trace=trace,events=events,checks=checks.rows,decisions=json.loads(json.dumps(decisions,allow_nan=False)),
                ticks=ticks,alarm=detector.alarm,success=score["success"],order=order,end=end)


def assess(trial, fixture):
    events=trial["events"]
    trace=trial["trace"]
    steps=len(events)
    fault=FIXTURES[fixture].get("step")
    reached=fault is None or steps>=fault
    lower=trial["ticks"]
    fingers=lower["fingers"][:120]
    table=lower["table"][:120]
    touch=next((i for i,v in enumerate(table,1) if v),None)
    limit=touch-1 if touch else len(fingers)
    loss=next((i+1 for i in range(limit-4) if fingers[i:i+5]==[0]*5),None)
    stable=(len(fingers)==120 and fingers[-5:]==[2]*5 and not any(table[-5:]))
    aligned=steps>=66 and dist(trace[66]["block"],trace[66]["goal"])<=.025
    released=(steps>=69 and all(e["sent"][3]==1 for e in events[66:69])
              and lower["fingers"][175:180]==[0]*5 and trace[69]["table"])
    return dict(reached=reached,steps=steps,end=trial["end"],success=trial["success"],
          gate_reason=trial["checks"][-1]["gate"]["reason"] if trial["end"]=="gate_blocked" else None,
          mismatches=[e["step"] for e in events if e["mismatch"]],
          restored=[e["step"] for e in events if e["restored"]],
          actuator_changes=[e["step"] for e in events if e["driver"]!=e["latched"]],
          monitor_tick=trial["alarm"]["tick"] if trial["alarm"] else None,
          touch=touch,dual_at_table=bool(touch and fingers[touch-1]==2),loss=loss,
          stable=stable,aligned=aligned,released=released,
          controlled=bool(stable and aligned and released and not touch and trial["success"]))
