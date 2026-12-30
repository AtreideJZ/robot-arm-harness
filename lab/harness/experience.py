"""One optional ranking hint. Keep historical rows and simulator access out of the planner."""
from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib.metadata import version
import json
from math import dist
from pathlib import Path

from .checkpoints import OnlineCheckpointTask
from .planner import DecisionContext, PreferenceContext


THRESHOLDS_MM = tuple(range(270, 316, 5))
MIN_HITS, MIN_RESCUES, MIN_SHARE = 8, 3, .25
MAX_DETOUR_M, MIN_FIRST_SAVING_M = .015, .040
SCHEMA = "route-preference-v1"
HINTS = {"candidate": "SHORT_FIRST", "neutral": "KEEP_CHOICE"}


def fingerprint():
    """Invalidate the evidence when the local physics, skill or admission contract changes."""
    here = Path(__file__).resolve().parent
    files = [here.parent/"arm.py", here.parent/"uv.lock", *sorted(here.glob("*.py"))]
    return dict(schema=SCHEMA,
                versions={k: version(k) for k in ("gymnasium", "gymnasium-robotics", "mujoco", "numpy")},
                sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in files})


def identifier(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Geometry:
    task: str
    baseline: str
    first_m: float
    other_first_m: float
    detour_m: float

    def matches(self, threshold_mm):
        return (self.task == "place" and self.detour_m <= MAX_DETOUR_M
                and self.first_m - self.other_first_m >= MIN_FIRST_SAVING_M
                and self.first_m >= threshold_mm / 1000)


def geometry(task, start, goal, a, b):
    """Use only the public XY positions at the same decision boundary as GlobalPlanner."""
    sa, sb, ab = dist(start, a), dist(start, b), dist(a, b)
    via_a, via_b = sa + ab + dist(b, goal), sb + ab + dist(a, goal)
    if via_b < via_a - 1e-9:
        return Geometry(task, "BA", sb, sa, via_a - via_b)
    return Geometry(task, "AB", sa, sb, via_b - via_a)


def eligible(row):
    return (row["hits"] >= MIN_HITS and row["rescues"] >= MIN_RESCUES
            and row["rescues"] / row["hits"] >= MIN_SHARE
            and row["harm"] == row["unresolved"] == 0
            and row["hits"] == row["rescues"] + row["both_pass"])


def select_threshold(rows):
    """Primary criterion is recovered failures. Avoid unnecessary switches on ties."""
    return max((r for r in rows if eligible(r)),
               key=lambda r: (r["rescues"], -r["both_pass"], r["threshold_mm"]), default=None)


def sweep(evidence):
    """One independent vote per start, including non-recoveries and contrary evidence."""
    starts = set()
    grid = [dict(threshold_mm=t, hits=0, rescues=0, harm=0, both_pass=0, unresolved=0)
            for t in THRESHOLDS_MM]
    for row in evidence:
        if row["start_id"] in starts:
            raise ValueError("Repeated physical start")
        starts.add(row["start_id"])
        x = Geometry(**row["features"])
        a, b = row["free"], row["alternative"]
        if a["order"] != x.baseline or b["order"] != x.baseline[::-1]:
            raise ValueError("Missing counterfactual")
        label = "unresolved"
        if a["success"]:
            label = "both_pass" if b["success"] else "harm"
        elif (b["success"] and a["stop"] == "possible_slip" and a["reason"] == "gate_blocked"
              and a["stage"] == "lower" and a["steps"] >= 60):
            label = "rescues"
        for cell in grid:
            if x.matches(cell["threshold_mm"]):
                cell["hits"] += 1
                cell[label] += 1
    return grid


@dataclass(frozen=True, slots=True)
class RouteMemory:
    mode: str
    memory_id: str | None = None
    threshold_mm: int | None = None

    def __post_init__(self):
        if self.mode == "empty" and self.memory_id is None and self.threshold_mm is None:
            return
        if (self.mode not in HINTS or self.threshold_mm not in THRESHOLDS_MM
                or not self.memory_id or len(self.memory_id) != 64):
            raise ValueError("Invalid frozen preference")

    def retrieve(self, ctx, options):
        log = dict(memory_id=self.memory_id, injected=False, reason="not_free_selection")
        if (type(ctx) is not DecisionContext or not isinstance(ctx.spec, OnlineCheckpointTask)
                or ctx.state.completed != "Pick" or ctx.state.visited or ctx.check is None
                or ctx.check.verdict != "held" or set(options.targets) != {"A", "B"}):
            return ctx, log
        obs = ctx.state.obs
        x = geometry(ctx.spec.task, obs.block_xyz_m[:2], obs.goal_xyz_m[:2],
                     ctx.spec.target("A")[:2], ctx.spec.target("B")[:2])
        log.update(features=asdict(x), threshold_mm=self.threshold_mm)
        if self.mode == "empty" or not x.matches(self.threshold_mm):
            log["reason"] = "empty" if self.mode == "empty" else "outside_scope"
            return ctx, log
        log.update(injected=True, reason="matched")
        # Never send the evidence ledger, true outcomes, layout IDs, or future drift.
        return PreferenceContext(ctx.request_id, ctx.plan_version, ctx.spec, ctx.state,
                                 ctx.check, ctx.pending, ctx.remaining_steps, ctx.feedback,
                                 memory_refs=(self.memory_id,), hint=HINTS[self.mode]), log


def load_memory(folder, mode="candidate"):
    """Reproduce the frozen selection before exposing a compact read-only hint."""
    if mode == "empty":
        return RouteMemory("empty")
    if mode not in HINTS:
        raise ValueError("Unknown memory mode")
    folder = Path(folder)
    card = json.loads((folder/"candidate.json").read_text(encoding="utf8"))
    if card["contract"] != fingerprint() or card["schema"] != SCHEMA:
        raise ValueError("Incompatible experience or skill version")
    if card["id"] != identifier({k: v for k, v in card.items() if k != "id"}):
        raise ValueError("Candidate changed")
    ledger = (folder/"evidence.jsonl").read_bytes()
    if sha256(ledger).hexdigest() != card["evidence_sha256"]:
        raise ValueError("Evidence ledger changed")
    grid = sweep(map(json.loads, ledger.splitlines()))
    if grid != card["grid"]:
        raise ValueError("Counts do not reproduce")
    choice = select_threshold(grid)
    if not choice or card["selection"] != choice:
        raise ValueError("No supported preference")
    memory_id = identifier([card["id"], HINTS[mode]])
    return RouteMemory(mode, memory_id, choice["threshold_mm"])
