"""Evaluator-owned session. Only serialized snapshots cross the respondent boundary."""
from hashlib import sha256
import json

from blind_data import encode, require

LAYERS = ("observations","commands","target_reads","audit_targets")


def fingerprint(value):
    return sha256(encode(value).encode()).hexdigest()


class Session:
    """A fixed sequence for calibration. Submissions cannot be overwritten or rescored in place."""
    def __init__(self, evidence, offline=False):
        self._bank=json.loads(encode(evidence))
        self._view={"observations":self._bank["observations"]}
        self._history=[]
        self._layers=LAYERS if offline else LAYERS[:3]
        require(not offline or "audit_targets" in evidence,"missing offline audit")

    def snapshot(self):
        return encode(self._view)

    def submit(self, answer):
        require(len(self._history)<len(self._view),"already submitted")
        self._history.append(dict(view=fingerprint(self._view),answer=json.loads(encode(answer))))

    def _reveal(self, name, first, last):
        require(len(self._history)==len(self._view) and len(self._history)<len(self._layers),
                "submit before opening another layer")
        require(name==self._layers[len(self._history)],"wrong evidence order")
        require(type(first) is int and type(last) is int and
                61<=first<=last<=self._view["observations"][-1]["step"],"invalid range")
        self._view[name]=[r for r in self._bank[name] if first<=r["step"]<=last]
        return self.snapshot()

    def commands(self,first,last):
        return self._reveal("commands",first,last)

    def target_reads(self,first,last):
        return self._reveal("target_reads",first,last)

    def offline_audit(self,first,last):
        return self._reveal("audit_targets",first,last)

    def close(self):
        require(len(self._history)==len(self._layers),"unfinished session")
        return json.loads(encode(self._history))


def fixed_views(packet,offline=False):
    """Reconstruct authoritative full-window views, independently of session state."""
    d={}
    for name in (LAYERS if offline else LAYERS[:3]):
        d={**d,name:packet[name]}
        yield name,d

