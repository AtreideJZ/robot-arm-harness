"""Post-hoc sensitivity analysis only. Does not update versions or open the exam."""
import json
from pathlib import Path
import sys
from blind_data import require, sha, write
from audit_online import read
from feedback_policy import choose, residual


def examine(root):
    output = {}
    for arm in ("targeted","random"):
        entries = []
        for stage in ("r1","r2"):
            f = root/(stage+"-"+arm)
            grade = read(f/"verification.json")
            require(sha(f/"cases.jsonl")==grade["cases"],"training cases changed")
            rows = list(map(json.loads,(f/"cases.jsonl").read_bytes().splitlines()))
            prior = grade["update"]["before"]
            require(choose(rows,prior)==grade["update"],"changed selection")
            def case(group):
                choice = choose(group,prior)["selected"]
                return dict(n=len(group)//2,selected=choice,remaining=residual(group,choice))
            entries.append(dict(original=case(rows),
                without_opened=case([r for r in rows if r["input"]["symptom"]!="opened"]),
                without_gate_stop=case([r for r in rows if r["input"]["symptom"]!="gate_stop"]),
                no_feedback=case([])))
        output[arm] = entries
    return output


if __name__=="__main__":
    root = Path(sys.argv[1])
    data = examine(root)
    path = root/"sensitivity.json"
    if not path.exists():
        write(path,data)
    require(data==read(path),"sensitivity drift")
    print(data)
