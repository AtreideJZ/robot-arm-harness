"""Make a self-contained H.264 replay from the two physical camera feeds."""
from functools import lru_cache
from pathlib import Path
import os
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from arm import STAGES, TITLES, contacts
from camera import Scene, SAMPLES, WIDTH

FPS = 25
LEAD, TAIL = 20, 36
SIZE = (1440, 900)
INK, PAPER = "#142635", "#F4F8FA"
DIM, LINE = "#526978", "#D5E1E6"
ORANGE, BLUE, TEAL = "#DD530A", "#146FAD", "#007867"


@lru_cache(maxsize=48)
def font(size, bold=False, numeric=False):
    folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    filename = ("segoeuib.ttf" if bold else "segoeui.ttf") if numeric else (
        "msyhbd.ttc" if bold else "msyh.ttc")
    return ImageFont.truetype(str(folder / filename), size)


def label(draw, xy, value, size=22, color=INK, bold=False, align="lm", numeric=False):
    draw.text(xy, value, fill=color, font=font(size, bold, numeric), anchor=align)


def phases(trace):
    """Preserve repeated stages and identify them by their first control step."""
    starts = []
    attempt = 0
    for prev, row in zip(trace, trace[1:]):
        stage = row["stage"]
        if stage == prev["stage"]:
            continue
        if stage == "approach":
            attempt += 1
        title = STAGES[stage]
        if stage == "grasp" and row["action"][3] > 0:
            title = "张爪"
        if attempt > 1 and stage in ("approach", "descend", "grasp", "lift"):
            title = "再" + title
        starts.append((row["step"], attempt, title))
    return starts


def panel(scene, row, subframe, end=False):
    image = Image.new("RGB", SIZE, PAPER)
    close, wide = scene.shoot()
    image.paste(Image.fromarray(close), (0, 72))
    image.paste(Image.fromarray(wide).resize((400, 277), Image.Resampling.LANCZOS), (WIDTH, 72))
    d = ImageDraw.Draw(image)
    result, history = scene.result, scene.trace
    total = result["steps"]
    step = row["step"]
    progress = step - (1 - subframe / SAMPLES) if step else 0.
    starts = phases(history)
    active = max(0, sum(first <= step for first, _, _ in starts) - 1)
    pos = scene.raw.data.site("object0").xpos
    z0 = history[0]["block"][2]
    height = max(0., (pos[2] - z0) * 100)
    distance = np.linalg.norm(pos - result["goal"]) * 100
    hit = contacts(scene.raw)
    contact = ["未接触", "单指接触", "双指接触"][hit["fingers"]]
    # Title, engraved cube mark and synchronized overview.
    d.rectangle((0, 0, 1440, 71), fill=INK)
    d.polygon([(32, 26), (49, 17), (66, 26), (49, 35)], fill="#FFD099")
    d.polygon([(32, 28), (48, 37), (48, 55), (32, 46)], fill="#FF9744")
    d.polygon([(50, 37), (66, 28), (66, 46), (50, 55)], fill="#EE6423")
    label(d, (84, 35), "机械臂实验室", 26, "white", True)
    d.line((281, 19, 281, 52), "#567080", 2)
    number = "02" if scene.air else "01"
    label(d, (309, 35), number, 25, "#65D9C3", True, numeric=True)
    label(d, (359, 35), TITLES[result["task"]], 27, "white", True)
    if row["stage"] in ("grasp", "lift") and row["action"][3] > 0:
        label(d, (580, 35), "故障注入 · 保持张爪", 21, "#FFD099", True)
    elif starts[active][1] > 1:
        label(d, (580, 35), "第 2 次抓取", 21, "#91EDD9", True)
    label(d, (1200, 35), "MuJoCo   /   Fetch", 22, "#C4D6E2", align="rm", numeric=True)
    label(d, (1408, 35), "0.2× 慢放", 22, "#91EDD9", True, "rm")
    d.line((1040, 72, 1040, 792), "#486171", 2)
    label(d, (1064, 102), "全景", 19, "#D0EBF5", True)
    label(d, (930, 35), f"SEED  {result['seed']:02d}", 18, "#C4D6E2", True, "rm", True)
    # HUD values are sampled at the rendered physics tick.
    label(d, (1070, 386), "夹爪", 20, DIM)
    label(d, (1410, 386), contact, 23, TEAL if hit["fingers"] == 2 else INK, True, "rm")
    label(d, (1070, 432), "方块", 20, DIM)
    label(d, (1410, 432), "接触桌面" if hit["table"] else "离开桌面", 23, INK, True, "rm")
    d.line((1070, 464, 1410, 464), LINE, 2)
    label(d, (1070, 499), "抬升高度", 20, DIM)
    label(d, (1250, 499), "距目标", 20, DIM)
    for x, val, color in [(1070, height, ORANGE), (1250, distance, INK)]:
        txt = f"{val:.1f}"
        label(d, (x, 547), txt, 40, color, True, numeric=True)
        label(d, (x + d.textlength(txt, font(40, True, True)) + 7, 553), "cm", 19, DIM, numeric=True)
    # Traces at completed environment steps. Both series use the same world origin.
    for x, title, color in [(1070, "夹爪", BLUE), (1176, "方块", ORANGE)]:
        d.ellipse((x, 605, x + 12, 617), fill=color)
        label(d, (x + 20, 611), title, 18, DIM)
    label(d, (1410, 611), "相对高度", 18, DIM, align="rm")
    for yy in (650, 705, 760):
        d.line((1070, yy, 1410, yy), LINE, 2)
    last = int(progress + 1e-8)
    for field, color in [("grip", BLUE), ("block", ORANGE)]:
        points = [(1070 + r["step"] * 340 / total, 760 - (r[field][2] - z0) * 440)
                  for r in history[:last + 1]]
        if len(points) >= 2:
            d.line(points, color, 4, joint="curve")
        x, y = points[-1]
        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=color)
    # Skill timeline and final score. The green ring is a visual guide only.
    d.rectangle((0, 792, SIZE[0], SIZE[1]), fill=INK)
    step_width = 1010 / len(starts)
    for j, (_, _, title) in enumerate(starts):
        left = 26 + j * step_width
        d.rounded_rectangle((left, 814, left + step_width - 8, 820), 3,
                            fill="#56DCC2" if j <= active else "#42596B")
        label(d, (left + (step_width - 8) / 2, 853), title, 20 if len(starts) > 9 else 25,
              "#72E6CF" if j == active else ("#FAFDFF" if j < active else "#A4BAC8"),
              j == active, "mm")
    if end:
        passed = result["success"]
        status = {"gate_blocked": "门禁已拦截", "retry_exhausted": "重抓仍未成功",
                  "retry_budget_insufficient": "重抓预算不足"}.get(result["end_reason"], "未通过")
        label(d, (1070, 827), "验收通过" if passed else status, 24,
              "#72E6CF" if passed else "#FFB47C", True)
        label(d, (1070, 865), f"最终误差  {result['final_error_m'] * 1000:.1f} mm", 22, "white")
    else:
        label(d, (1070, 827), f"第 {step:02d} / {total} 步", 22, "white", True)
        label(d, (1070, 865), f"仿真时间  {progress * result['dt']:.2f} s", 19, "#C4D6E2")
    return image


def encode(folder, runs):
    output = folder / "replay.mp4"
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-n", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1440x900", "-r", str(FPS),
               "-i", "pipe:0", "-an", "-c:v", "libx264", "-threads", "4", "-preset", "fast",
               "-pix_fmt", "yuv420p", "-crf", "17", "-g", str(FPS), "-movflags", "+faststart",
               str(output)]
    chapters = []
    n = 0
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for result, trace in runs:
            print(f"Rendering {result['task']}...", flush=True)
            chapters.append(dict(start=n / FPS, name=TITLES[result["task"]], phases=[]))
            with Scene(result, trace) as scene:
                titles = {i: title for i, _, title in phases(trace)}
                carry = [r["step"] for r in trace if r["stage"] == "carry"]
                cover = carry[(len(carry)-1)//2] if carry else None
                for row, subframe in scene.play():
                    if subframe == 1 and row["step"] in titles:
                        chapters[-1]["phases"].append([titles[row["step"]], n / FPS])
                    frame = panel(scene, row, subframe)
                    if row["step"] == cover and subframe == SAMPLES:
                        frame.save(folder / (result["task"] + ".png"))
                    copies = LEAD if not row["step"] else 1
                    pixels = frame.tobytes()
                    for _ in range(copies):
                        encoder.stdin.write(pixels)
                    n += copies
                final = panel(scene, row, subframe, end=True).tobytes()
                for _ in range(TAIL):
                    encoder.stdin.write(final)
                n += TAIL
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("Video encoding failed")
    return {"fps": FPS, "frames": n, "speed": 1 / SAMPLES, "duration_s": n / FPS,
            "chapters": chapters, "observations_verified": True}
