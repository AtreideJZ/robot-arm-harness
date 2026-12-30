"""3.6.2 Fetch pulse experiments. Same scheduler/Monitor/Gate as command_sim.
Read-only samples at 0 and 38 ms. A positive-time perturbation follows that tick's read.
"""
from dataclasses import replace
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
from blind_data import require

PHASES = (0, 38)
FIXTURES = {
    "clean": {},
    "send61": dict(step=61, before=.005),
    "send62": dict(step=62, before=.009),
    "send64": dict(step=64, before=.006),
    "send66": dict(step=66, before=1.),
    "early66": dict(step=66, at=0),
    "pulse61": dict(step=61, at=26),
    "pulse62": dict(step=62, at=34),
    "pulse63": dict(step=63, at=36),
    "pulse64": dict(step=64, at=36),
    "gap64": dict(step=64, at=38),
    "slide": dict(step=64, friction=.01),
}


def advance(raw, sent, fault, step, ticks, detector):
    m,d = raw.model,raw.data
    raw._set_action(np.asarray(sent, np.float32))
    driver = d.ctrl.tolist()
    reads, applied = [], []
    if not 61 <= step <= 67:
        require(not fault, "fault outside window")
        mujoco.mj_step(m,d,nstep=20)
    else:
        ids = [m.geom(k).id for k in ("robot0:l_gripper_finger_link",
                                      "robot0:r_gripper_finger_link","object0")]
        original = m.geom_friction[ids].copy()
        require(np.all(original[:,0] == 1), "dirty friction")
        try:
            if "friction" in fault:
                m.geom_friction[ids] = original * fault["friction"]
            for ms in range(0,40,2):
                if ms == 0 and fault.get("at") == 0:
                    raw._utils.ctrl_set_action(m,d,np.r_[np.zeros(7),1.,1.])
                if ms in PHASES:
                    reads.append(dict(ms=ms, observed=d.ctrl.tolist()))
                if ms and ms == fault.get("at"):
                    raw._utils.ctrl_set_action(m,d,np.r_[np.zeros(7),1.,1.])
                applied.append(d.ctrl.tolist())
                mujoco.mj_step(m,d)
                tick = (step-61)*20 + ms//2 + 1
                if tick<=120 and tick%5==0:
                    detector.read(tick,public_obs(raw._get_obs(),step))
                contacts=arm.contacts(raw)
                ticks.append([tick,contacts["fingers"],contacts["table"],float(m.geom_friction[ids[-1],0])])
                require(d.ctrl.tolist()==applied[-1], "unrecorded change")
        finally:
            m.geom_friction[ids]=original
    raw._step_callback()
    return dict(driver=driver, reads=reads, applied=applied)


def run(env, layout, name):
    raw=env.unwrapped
    root=reset_fetch(env,layout["seed"],layout["goal_xy"])
    if (raw.n_substeps!=20 or abs(raw.model.opt.timestep-.002)>1e-12 or raw.model.nu!=2
            or raw.block_gripper or raw.model.npair or root["desired_goal"].tolist()!=layout["goal_xyz"]
            or root["achieved_goal"][:2].tolist()!=layout["reset_xy"]):
        raise ValueError("Unexpected Fetch setup")
    initial=public_obs(root,0)
    spec=OnlineCheckpointTask.from_task(TaskSpec("place",initial.goal_xyz_m,initial.block_xyz_m[2],80))
    checks=Checks(spec,initial,[],enforce=True)
    guard=CommandGuard(checks,"shadow")
    planned=Planning(GlobalPlanner())
    fixture=FIXTURES[name]
    trace=[arm.sample(raw,root,0,"reset")]
    events,decisions=[],[]
    ticks=[]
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
        plant=advance(raw,sent,fault,index,ticks,detector)
        events.append(dict(**log,**plant))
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



