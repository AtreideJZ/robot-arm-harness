"""3.6.1 trusted runner. No key, offline audit or grader needed for a run."""
import argparse
import json
from pathlib import Path

from blind_data import HERE, RESULTS, encode, online_packets, require, sha, write
from blind_session import fingerprint
from query_agent import decide

TOOLS = ("commands", "target_reads")
MODES = ("unknown", "motion", "fixed", "adaptive", "given", "reads_first")
OLD = RESULTS / "phase3-6-0-run"
BANK = RESULTS / "phase3-6-0-bank"
BUDGET = 2


def contract():
    original = json.loads((OLD / "receipt.json").read_bytes())
    require(original["bank"] == sha(BANK / "manifest.json"), "wrong bank")
    for name, digest in original["sources"].items():
        require(sha(HERE / name) == digest, "3.6.0 source changed")
    return dict(phase="3.6.1", budget=BUDGET, modes=list(MODES), original=sha(OLD / "receipt.json"),
                bank=original["bank"], sources={n: sha(HERE / n) for n in
                ("query_agent.py", "query_lab.py", "query_grade.py")},
                target=dict(locatable=220, unresolved=296, normal=110, predicted_calls=916),
                unit="one tool over one inclusive interval, including empty sampling windows",
                pass_rule="no lost or incorrect diagnoses, valid evidence, no unsafe actions, fewer calls")


class Interview:
    """No grade feedback. Each tool may be requested once, in either order."""
    def __init__(self, packet, given=False):
        self._tools = {k: packet[k] for k in TOOLS}
        self._visible = {"observations": packet["observations"]}
        if given:
            self._visible.update(self._tools)
        self._done = False
        self._history = []

    def snapshot(self):
        require(not self._done, "session closed")
        return encode(self._visible)

    def commit(self, decision):
        snapshot = self.snapshot()
        decision = json.loads(encode(decision))
        require(type(decision) is dict and set(decision) == {"answer", "request", "reason"},
                "invalid decision")
        event = dict(view=fingerprint(json.loads(snapshot)), **decision)
        request = decision["request"]
        if request is None:
            self._done = True
        else:
            require(len(self._history) < BUDGET, "query limit")
            require(type(request) is dict and set(request) == {"tool", "first", "last"}, "bad query")
            name, first, last = (request[k] for k in ("tool", "first", "last"))
            require(name in TOOLS and name not in self._visible, "unavailable tool")
            require(type(first) is type(last) is int and
                    61 <= first <= last <= self._visible["observations"][-1]["step"], "invalid range")
            rows = [r for r in self._tools[name] if first <= r["step"] <= last]
            require([r["step"] for r in rows] == list(range(first, last + 1)), "missing window")
            self._visible[name] = rows
            event["returned"] = rows
        self._history.append(event)
        return self._done

    def sealed(self):
        require(self._done, "unfinished")
        return json.loads(encode(self._history))


def solve(packet, mode):
    session = Interview(packet, given=mode == "given")
    while not session.commit(decide(mode, session.snapshot())):
        pass
    return session.sealed()


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    design = out / "design.json"
    write(design, contract())
    log = out / "episodes.jsonl"
    with log.open("x") as f:
        for packet in online_packets(BANK):
            f.write(encode({mode: solve(packet, mode) for mode in MODES}) + "\n")
    write(out / "receipt.json", dict(design=sha(design), log=sha(log)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
