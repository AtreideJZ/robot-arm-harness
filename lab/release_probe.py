"""3.6.7. Silent-release checks from visible joints, command evidence and readbacks."""
import json
from math import isfinite

from verify_agent import propose

MODES = ("legacy", "conflict", "routine", "selective", "inspect_all")


def position(snapshot):
    q = json.loads(snapshot)
    propose(snapshot)
    if q["symptom"] != "opened":
        return None
    refs = {(i,key):v for src,i,_,key,v in q["refs"] if src=="observations"}
    if refs.get((67,"stage"))!="release":
        raise ValueError("expected release observation")
    joints = refs.get((66,"joints"))
    if (not isinstance(joints,list) or len(joints)!=2 or
            not all(type(x) in (int,float) and isfinite(x) for x in joints)):
        raise ValueError("missing pre-release joints")
    return sum(joints)*500  # metres to mm, mean of two finger positions


def calibrate(pairs):
    stable = [mm for mm,lost in pairs if not lost]
    lost = [mm for mm,lost in pairs if lost]
    if not stable or not lost or max(stable)>=min(lost):
        raise ValueError("no separating gap in development data")
    return dict(stable=len(stable),lost=len(lost),stable_max=max(stable),lost_min=min(lost),
                threshold=(max(stable)+min(lost))/2)


def plan(snapshot,threshold,mode):
    if mode not in MODES or not isfinite(threshold):
        raise ValueError("invalid policy")
    a = propose(snapshot)["action"]
    q = json.loads(snapshot)
    mm = position(snapshot)
    if mm is None or mode=="legacy":
        return dict(first=a,review=False)
    review = (mode=="inspect_all" or
              mode=="conflict" and q["finding"] in ("target","send") or
              mode in ("selective","routine") and mm>=threshold)
    # A visible command conflict can be checked directly. No visible conflict
    # calls for dense read-only sampling before proposing a target correction.
    first = "dense" if review and q["finding"] not in ("send","target") else "none"
    return dict(first=first,review=review)


def follow(snapshot,threshold,mode,receipt):
    request = plan(snapshot,threshold,mode)
    if not request["review"]:
        return None
    r = json.loads(receipt)
    if set(r)!={"mm","mismatch"} or type(r["mm"]) not in (float,int) or not isfinite(r["mm"]):
        raise ValueError("unexpected receipt")
    if type(r["mismatch"]) is not bool:
        raise ValueError("invalid mismatch")
    if mode in ("routine","selective") and r["mm"]<threshold:
        return None
    layer = json.loads(snapshot)["finding"]
    if layer=="send":
        return "send"
    if layer=="target" or request["first"]=="dense" and r["mismatch"]:
        return "target" if mode=="routine" else "fast"
    return None
