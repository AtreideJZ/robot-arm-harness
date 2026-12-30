"""3.5.4. Isolated Fetch plant, with an actuator target check after command_guard."""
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


from command_sim import assess as command_score


# The fault injector runs independently of the reader's schedule. Positive times
# are *after* any read at that instant, just before the next integration.
FIXTURES = {
    "clean": {},
    "early": dict(step=66, value=1., at_ms=0),
    "late2": dict(step=66, value=1., at_ms=2),
    "late4": dict(step=66, value=1., at_ms=4),
    "release": dict(step=67, value=-1., at_ms=0),
    "slide": dict(step=66, friction=.01),
    "shed": dict(step=61, friction=.01, push=200.),
}
MODES = ("shadow", "once", "poll4", "poll2")
READS = {"shadow":[0], "once":[0], "poll4":list(range(0,40,4)), "poll2":list(range(0,40,2))}


class TargetCheck:
    """One absolute reference per command. No fault, contact or force inputs."""
    def __init__(self, mode, joints, sent):
        if mode not in MODES or len(joints)!=2 or sent not in (-1.,1.):
            raise ValueError("Bad target contract")
        # Fetch exposes joint positions in reverse order to its actuators.
        self.expected = tuple(float(q)+sent for q in reversed(joints))
        if not np.isfinite(self.expected).all():
            raise ValueError("Non-finite target")
        self.mode = mode
        self.next = 0

    def read(self, ms, ctrl):
        times = READS[self.mode]
        if self.next>=len(times) or ms!=times[self.next]:
            raise ValueError("Stale or skipped readback")
        self.next+=1
        if len(ctrl)!=2 or not np.isfinite(ctrl).all():
            raise ValueError("Invalid readback")
        observed = tuple(float(v) for v in ctrl)
        mismatch = observed!=self.expected
        restore = mismatch and self.mode!="shadow"
        if restore:
            ctrl[:] = self.expected
            if tuple(ctrl)!=self.expected:
                raise ValueError("Write did not persist")
        return dict(ms=ms, observed=list(observed), mismatch=mismatch, restored=restore)


def advance(raw, sent, joints, disturbance, step, ticks, detector, capture, mode):
    m,d = raw.model,raw.data
    # Outside the placement window, all policies do just the initial check.
    window = 61<=step<=69
    schedule = mode if window or mode=="shadow" else "once"
    reader = TargetCheck(schedule,joints,sent[3])
    raw._set_action(np.asarray(sent,np.float32))
    driver = d.ctrl.tolist()
    if tuple(driver)!=reader.expected:
        raise ValueError("Unexpected Fetch driver conversion")
    reads,applied=[],[]

    def change():
        value=disturbance["value"]
        raw._utils.ctrl_set_action(m,d,np.r_[np.zeros(7),[value]*2])

    if disturbance.get("at_ms")==0:
        change()
    reads.append(reader.read(0,d.ctrl))
    if not window:
        if disturbance:
            raise ValueError("Out-of-window disturbance")
        applied.append(d.ctrl.tolist())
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
                ms=2*(j-1)
                if ms and ms in READS[schedule]:
                    reads.append(reader.read(ms,d.ctrl))
                if ms and ms==disturbance.get("at_ms"):
                    change()
                applied.append(d.ctrl.tolist())
                mujoco.mj_step(m,d)
                tick=(step-61)*20+j
                reading=raw._get_obs()
                if tick<=120 and tick%5==0:
                    detector.read(tick,public_obs(reading,step))
                if d.ctrl.tolist()!=applied[-1]:
                    raise ValueError("Unexpected change during integration")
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
    return dict(driver=driver, latched=applied[0], reads=reads, applied=applied)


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
    guard=CommandGuard(checks,"enforce")
    if mode not in MODES:
        raise ValueError("Unknown readback mode")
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
        sent,log=guard.resolve(reference,index-1)
        fault=fixture if fixture.get("step")==index else {}
        plant=advance(raw,sent,trace[-1]["observation"][9:11],fault,index,ticks,detector,capture,mode)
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


def assess(trial, name):
    # Keep 3.5.3 contact and task metrics. Release must now also reach the actuators.
    result=command_score(trial,"clean")
    result.pop("actuator_changes")
    fixture=FIXTURES[name]
    result["reached"]=result["steps"]>=fixture.get("step",0)
    alerts=[]
    bad=[]
    for event in trial["events"]:
        step=event["step"]
        alerts.extend([step,r["ms"],r["restored"]] for r in event["reads"] if r["mismatch"])
        bad.extend([step,i*2] for i,a in enumerate(event["applied"]) if a!=event["driver"])
    result.update(alerts=alerts, wrong_ticks=len(bad), first_wrong=bad[0] if bad else None,
                  restored_target=any(hit[2] for hit in alerts),
                  reads=sum(len(e["reads"]) for e in trial["events"]))
    result["released"]=result["released"] and not any(67<=s<=69 for s,_ in bad)
    result["controlled"]=result["controlled"] and result["released"]
    return result
