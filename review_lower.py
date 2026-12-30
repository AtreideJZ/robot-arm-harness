"""Render 2 ms physics ticks for diagnosis. Keep control observations at 40 ms."""
import argparse
import base64
import gzip
from io import BytesIO
import json
from pathlib import Path

import mujoco
import numpy as np
from PIL import Image

import arm
from audit_online import records,read
from audit_routes import digest
from camera import Scene,camera,guides
from demo import HERE,write_json
from grade_lower import sealed
from lower_trials import fixtures
from review_routes import pack


class Close(Scene):
    def __enter__(self):
        self.m.vis.quality.shadowsize=1024
        self.renderer=mujoco.Renderer(self.m,288,432)
        self.closeup=camera(137,-14,.395,[*self.result["goal"][:2],.507])
        return self

    def frame(self):
        self.renderer.update_scene(self.raw.data,camera=self.closeup)
        guides(self.renderer.scene,self.result["goal"],False)
        buf=BytesIO()
        Image.fromarray(self.renderer.render()).save(buf,format="WEBP",quality=78,method=2)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def render(active,b,f,frames,base):
    trace=active["trace"][:61]+b["trace"]
    indices=[]
    with Close(b["result"],trace) as scene:
        raw=scene.raw
        for r in trace[:67]:
            s=r["step"]
            if s:
                raw._set_action(np.asarray(r["action"],np.float32))
                if s<=60:
                    mujoco.mj_step(scene.m,raw.data,nstep=20)
                else:
                    for sub in range(20):
                        mujoco.mj_step(scene.m,raw.data)
                        j=(s-61)*20+sub
                        if arm.contacts(raw)!={k:b["ticks"][k][j] for k in ("fingers","table")}:
                            raise ValueError("Different replay contact")
                        if base and s<f["start"]:
                            indices.append(base[j+1])
                        else:
                            indices.append(len(frames))
                            frames.append(scene.frame())
                raw._step_callback()
            if s==60:
                if base:
                    indices.append(base[0])
                else:
                    indices.append(len(frames))
                    frames.append(scene.frame())
            obs=raw._get_obs()
            np.testing.assert_allclose(obs["observation"],r["observation"],rtol=0,atol=1e-8)
            np.testing.assert_allclose(obs["desired_goal"],r["goal"],rtol=0,atol=1e-8)
        if len(indices)!=121:
            raise ValueError("Lost a physics tick")
    return indices


def capture(protocol,source,grade,out):
    _,receipt=sealed(protocol,source)
    stats=read(grade/"verification.json")
    if (stats["raw_sha256"]!=receipt["raw_sha256"]
            or stats["cases_sha256"]!=digest(grade/"cases.jsonl")):
        raise ValueError("Detached grade")
    rows=list(map(json.loads,(grade/"cases.jsonl").read_bytes().splitlines()))
    # Descriptive examples selected after grading. No rates from this subset.
    seeds=[next(r["seed"] for r in rows if r["kind"]=="clean" and r["current"]["status"]=="false_stop"),
           next(r["seed"] for r in rows if r["kind"]=="clean" and r["stratum"]=="natural")]
    delayed=next((r for r in rows if r["truth"]["recontact_tick"] and
                  r["current"]["status"]==r["axes_grip"]["status"]=="timely" and
                  (r["current"]["alarm"]-60)*20 < r["truth"]["recontact_tick"]
                  <= (r["axes_grip"]["alarm"]-60)*20),None)
    if delayed and delayed["seed"] not in seeds:
        seeds.append(delayed["seed"])
    selected={}; frames=[]
    for raw in records(source/"raw.jsonl.gz"):
        x=raw["layout"]
        if x["seed"] not in seeds:
            continue
        examples={}
        for f in fixtures():
            name=f["name"]
            b=raw["branches"][name]
            prefix=examples["clean"]["frames"] if examples else None
            indices=render(raw["active"],b,f,frames,prefix)
            case=next(r for r in rows if r["seed"]==x["seed"] and r["fixture"]==name)
            examples[name]=dict(frames=indices,ticks=b["ticks"],case=case,
                                samples=b["shadow"]["samples"])
        selected[x["seed"]]=dict(layout=x,examples=examples)
        print("Replayed",x["seed"],"total frames",len(frames),flush=True)
        if len(selected)==len(seeds):
            break
    if set(selected)!=set(seeds):
        raise ValueError("Missing matched layout")
    out.mkdir(parents=True,exist_ok=False)
    cache=out/"frames.json.gz"
    with gzip.open(cache,"wt",encoding="utf8",compresslevel=1) as log:
        json.dump(dict(layouts=[selected[k] for k in seeds],frames=frames,stats=stats,
                       fixtures=fixtures()),log,allow_nan=False,separators=(",",":"))
    count=len(selected)*len(fixtures())
    write_json(out/"verification.json",dict(seeds=seeds,branches=count,public_observations=count*67,
               contact_ticks=count*120,frames=len(frames),timestep_ms=2,raw_sha256=stats["raw_sha256"],
               cases_sha256=stats["cases_sha256"],cache_sha256=digest(cache),script=digest(Path(__file__))))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture",type=Path)
    mode.add_argument("--pack",type=Path)
    cli.add_argument("--grade",type=Path)
    cli.add_argument("--protocol",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if args.capture:
        if not args.protocol or not args.grade:
            cli.error("Capture needs a protocol and matching grade")
        capture(args.protocol,args.capture,args.grade,args.out)
    else:
        pack(args.pack,args.out,HERE/"lower.html.in")
