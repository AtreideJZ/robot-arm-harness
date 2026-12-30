"""One bounded planning round at a skill boundary. Only the scheduler can commit."""
from copy import deepcopy
from dataclasses import asdict, dataclass, field
import json
from math import isfinite
from queue import Empty, Queue
from threading import Thread
from time import perf_counter
from uuid import uuid4

from .admission import available, rejection
from .checkpoints import CheckpointTask, OnlineCheckpointTask, remaining
from .experience import RouteMemory
from .planner import Decision, DecisionContext, GlobalPlanner, Planner, Proposal, UpdatedContext


def _request(planner, context, timeout_s):
    # The worker has only a detached snapshot. A late response stays in its own queue.
    inbox = Queue(maxsize=1)

    def ask():
        try:
            reply = planner.propose(context)
        except TimeoutError:
            inbox.put((None, "planner_timeout"))
        except Exception:
            inbox.put((None, "planner_error"))
        else:
            inbox.put((reply, None))

    start = perf_counter()
    Thread(target=ask, daemon=True).start()
    try:
        reply, error = inbox.get(timeout=max(0., timeout_s - (perf_counter() - start)))
    except Empty:
        reply, error = None, "planner_timeout"
    elapsed = perf_counter() - start
    if elapsed >= timeout_s:
        reply, error = None, "planner_timeout"
    return reply, error, elapsed


def _snapshot(reply):
    """Keep malformed JSON-like replies for review without retaining live objects."""
    try:
        value = asdict(reply) if type(reply) is Proposal else reply
        if type(reply) is Proposal and reply.estimates_m is None:
            del value["estimates_m"]
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, RecursionError, OverflowError):
        return {"unserializable_type": type(reply).__name__}


@dataclass
class Planning:
    planner: Planner
    timeout_s: float = 2.
    allow_revision: bool = False
    memory: RouteMemory | None = None
    events: list[dict] = field(default_factory=list, init=False)

    def __post_init__(self):
        if self.memory is not None and (type(self.planner) is not GlobalPlanner
                                        or type(self.memory) is not RouteMemory):
            raise ValueError("Route preferences require the global online planner")
        if not isfinite(self.timeout_s) or not 0 < self.timeout_s <= 60:
            raise ValueError("Expected a planning timeout in (0, 60] seconds")

    def choose(self, spec, state, checks, *, update=None):
        """Return a scheduler decision and the cost of any reviewed retry."""
        options = available(spec, state, checks, update=update)
        final = "release_and_clear" if spec.task == "place" else "hold_in_air"
        pending = (final,)
        if isinstance(spec, CheckpointTask):
            pending = (*remaining(state.visited), final)
        elif state.completed != "Carry":
            pending = ("transport", *pending)
        if state.completed is None or options.retry:
            pending = ("acquire", *pending)

        feedback = None
        while True:
            args = (uuid4().hex, checks.gate.version, spec, state, checks.check, pending,
                    spec.max_steps - state.obs.step, feedback)
            if update is not None:
                ctx = UpdatedContext(*args, update=update)
            else:
                ctx = DecisionContext(*args,
                                      schema="fetch-online-v1" if isinstance(spec, OnlineCheckpointTask)
                                      else "fetch-checkpoints-v1" if isinstance(spec, CheckpointTask)
                                      else "fetch-planner-v1")
            if self.memory is not None:
                ctx, retrieval = self.memory.retrieve(ctx, options)
            reply, error, elapsed = _request(self.planner, deepcopy(ctx), self.timeout_s)
            reason = error or rejection(ctx, reply, options)
            required = None
            if reason:
                terminal = reason
                if options.gate_blocked and reason == options.reason:
                    terminal = "gate_blocked"
                if options.retry and reason == options.reason and spec.max_retries:
                    required = options.required_steps
                choice = Decision(None, terminal)
            elif reply.skill in ("Stop", "Refuse"):
                terminal = "planner_stop" if reply.skill == "Stop" else "planner_refused"
                if reply.skill == "Stop" and options.reason == "retry_disabled":
                    terminal = "lift_not_confirmed"
                choice = Decision(None, terminal)
            else:
                choice = Decision(options.plan[0], options.reason,
                                  reply.target if reply.skill == "CarryTo" else None)
                if options.retry:
                    required = options.required_steps

            revise = (self.allow_revision and feedback is None and bool(options.plan)
                      and reason in ("invalid_target", "unknown_skill", "stage_not_skill",
                                     "invalid_plan", "carry_required", "invalid_transition",
                                     "already_held", "malformed_proposal"))
            self.events.append(dict(
                context=asdict(ctx), planner=type(self.planner).__name__,
                planner_version=getattr(self.planner, "version", None),
                model_version=None, memory_version=None, cost=0, fallback=False,
                timeout_s=self.timeout_s, elapsed_ms=elapsed * 1000,
                candidates=options.candidates, required_steps=options.required_steps,
                proposal=_snapshot(reply), rejection=reason, revision_requested=revise,
                decision=asdict(choice), issued_version=None, first_executed_step=None,
                last_executed_step=None, first_stage=None))
            if self.memory is not None:
                self.events[-1].update(memory_version=self.memory.memory_id, retrieval=retrieval)
            if not revise:
                return choice, required
            feedback = reason

    def executed(self, stage, step):
        # Link to the exact applied vector in the existing per-step action log.
        event = self.events[-1]
        if event["first_executed_step"] is None:
            event.update(first_executed_step=step, first_stage=stage)
        event["last_executed_step"] = step
