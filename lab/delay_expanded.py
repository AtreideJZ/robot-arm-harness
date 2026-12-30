"""Development extension for the same pilot starts. Freeze added fixtures for fresh starts."""
import argparse
from pathlib import Path
import delay_collect

# Spawned workers import this entry point before receiving a layout.
delay_collect.FIXTURES.update({
    "soft64":dict(step=64, before=.0045),
    "short61":dict(step=61, at=34),
    "soft61":dict(step=61, before=.006)
})

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("split",choices=delay_collect.SIZES)
    for key in ("out","pilot","replay"):
        p.add_argument("--"+key,type=Path,required=key=="out")
    delay_collect.collect(**vars(p.parse_args()))
