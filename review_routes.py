"""Render paired Fetch replays from the 3.1 action archive into one offline page."""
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
from audit_routes import digest
from camera import SAMPLES, Scene, camera, guides, line
from demo import HERE, write_json
from harness.checkpoints import ORDERS


class RouteScene(Scene):
    height, width, quality = 464, 696, 83

    def __enter__(self):
        self.m.vis.quality.shadowsize = 1024
        self.renderer = mujoco.Renderer(self.m, self.height, self.width)
        self.closeup = camera(146, -32, .76, [1.31, .748, .565 if self.air else .525])
        return self

    def frame(self):
        self.renderer.update_scene(self.raw.data, camera=self.closeup)
        scene = self.renderer.scene
        guides(scene, self.result["goal"], self.air)
        colors = {"A": (.22, .29, .96, .94), "B": (.86, .13, .47, .94)}
        for name, (x, y, z) in self.result["route"]["checkpoints"]:
            angles = np.linspace(0, 2*np.pi, 29)
            radius = self.result["route"]["radius_m"]
            vertices = np.c_[x + radius*np.cos(angles), y + radius*np.sin(angles),
                             np.full(len(angles), z)]
            for a, b in zip(vertices, vertices[1:]):
                line(scene, a, b, .0017, colors[name])
            for h in np.arange(.405, z - .008, .016):
                line(scene, [x, y, h], [x, y, h + .006], .0011, colors[name])
        buf = BytesIO()
        Image.fromarray(self.renderer.render()).save(buf, format="WEBP", quality=self.quality, method=2)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def capture(source, out):
    archive = source / "raw.jsonl.gz"
    summary = json.loads((source/"verification.json").read_text(encoding="utf8"))
    if summary["raw_sha256"] != digest(archive):
        raise ValueError("Source archive differs from verified sweep")
    out.mkdir(parents=True, exist_ok=False)
    frames, pairs = [], []
    observations = 0
    with gzip.open(archive, "rt", encoding="utf8") as records:
        for record in records:
            data = json.loads(record)
            case = data["case"]
            pair = dict(case=case)
            if (data["AB"]["trace"][:22] != data["BA"]["trace"][:22]
                    or data["AB"]["actions"][:21] != data["BA"]["actions"][:21]):
                raise ValueError("Cannot share frames for different physical prefixes")
            for order in ORDERS:
                run = data[order]
                result, trace = run["result"], run["trace"]
                if not result["success"] or result["route"]["order"] != order:
                    raise ValueError("This comparison requires two completed routes")
                rows = []
                with RouteScene(result, trace) as scene:
                    for row, sub in scene.play():
                        if sub not in (0, SAMPLES):
                            continue
                        step = row["step"]
                        if (arm.contacts(scene.raw) != {k: row[k] for k in ("fingers", "table")}
                                or row["block"] != row["observation"][3:6] or step != len(rows)
                                or (step and run["actions"][step-1]["applied_action"] != row["action"])):
                            raise ValueError("Replay diverged")
                        if order == "BA" and step <= 21:
                            frame = pair["AB"]["rows"][step]["frame"]
                        else:
                            frame = len(frames)
                            frames.append(scene.frame())
                        rows.append(dict(frame=frame, step=step, block=row["block"], stage=row["stage"],
                                         target=row.get("target_id"), fingers=row["fingers"], table=row["table"],
                                         verdict=run["checks"][step]["monitor"]["verdict"]))
                observations += len(rows)
                pair[order] = dict(rows=rows, route=result["route"], goal=result["goal"])
            pairs.append(pair)
            print(case["task"], case["seed"], len(frames), "unique frames", flush=True)
    if len(pairs) != summary["layouts"]:
        raise ValueError("Missing pair")
    # Keep the render cache separate so UI changes never require simulation changes.
    payload = dict(summary=summary, pairs=pairs, frames=frames, source=source.name)
    with gzip.open(out/"frames.json.gz", "xt", encoding="utf8", compresslevel=1) as file:
        json.dump(payload, file, allow_nan=False, separators=(",", ":"))
    write_json(out/"verification.json", dict(
        observations=observations, unique_frames=len(frames), pairs=len(pairs),
        verified=["observation_25d", "goal", "block", "contacts", "applied_action", "prefix"],
        atol=1e-8, raw_sha256=summary["raw_sha256"], renderer_sha256=digest(Path(__file__)),
        cache_sha256=digest(out/"frames.json.gz")))


def pack(cache, out, template=HERE/"routes.html.in"):
    report = json.loads((cache/"verification.json").read_text(encoding="utf8"))
    if digest(cache/"frames.json.gz") != report["cache_sha256"]:
        raise ValueError("Corrupt render cache")
    with gzip.open(cache/"frames.json.gz", "rt", encoding="utf8") as file:
        data = file.read()
    html = template.read_text(encoding="utf8")
    if html.count("@ROUTES@") != 1:
        raise ValueError("Invalid template")
    out.mkdir(parents=True, exist_ok=False)
    path = out/"replay.html"
    path.write_text(html.replace("@ROUTES@", data.replace("<", r"\u003c")), encoding="utf8")
    write_json(out/"verification.json", dict(**report, template_sha256=digest(template),
                                             html_sha256=digest(path)))
    print(path.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--pack", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.capture:
        capture(args.capture, args.out)
    else:
        pack(args.pack, args.out)
