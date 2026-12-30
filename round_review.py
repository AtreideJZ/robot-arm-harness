"""4.0 render the two-round evidence and cumulative budget curve."""
import argparse
from html import escape
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

from audit_online import read
from audit_routes import digest
from demo import HERE, write_json


def costs(source):
    waves = []
    for n in range(3):
        path = source/f"wave{n}-receipt.json"
        waves.append(read(path)["count"] if path.exists() else 0)
    return dict(original=waves[0], verification=sum(waves[1:]),
                total=sum(waves), per_wave=waves)


def folder(name):
    if name == "r2-random":
        name += "-paired"
    prefix = "phase4-0-budget-v2-" if name.startswith("r2") or name == "final" else "phase4-0-"
    return HERE/"results"/f"{prefix}{name}"


def batch(folder):
    design, grade = read(folder/"design.json"), read(folder/"verification.json")
    return dict(split=grade["split"], arm=grade["arm"], round=design.get("round", 0),
                rule=design["rule"], modes=design["modes"], metrics=grade["metrics"],
                budget=design["contract"].get("per_arm_budget", 160),
                costs=costs(folder), design_sha256=digest(folder/"design.json"),
                grade_sha256=digest(folder/"verification.json"))


def emit(out):
    r = HERE/"results"
    train = read(r/"phase4-0-train-v10/verification.json")
    batches = {arm: batch(folder(arm)) for arm in
               ("r1-targeted", "r1-random", "r2-targeted", "r2-random")}
    comparisons = [read(r/"phase4-0-r1-comparison/comparison.json"),
                   read(r/"phase4-0-r2-comparison-v2/comparison.json")]
    release_path = r/"phase4-0-release-v2/assessment.json"
    release = read(release_path)
    final = batch(folder("final")) if (r/"phase4-0-final/verification.json").exists() else None
    curve = []
    for n, comparison in enumerate(comparisons, 1):
        curve.append(dict(round=n, cumulative_budget=sum(batches[f"r{i}-targeted"]["budget"] for i in range(1, n+1)),
                          targeted=comparison["targeted"]["gained"], random=comparison["random"]["gained"],
                          targeted_controlled=comparison["targeted"]["controlled"],
                          random_controlled=comparison["random"]["controlled"],
                          trials={arm: batches[f"r{n}-{arm}"]["metrics"][comparison["candidate"]][
                              str(comparison["phase"])]["trials"] for arm in ("targeted", "random")},
                          reads={arm: batches[f"r{n}-{arm}"]["metrics"][comparison["candidate"]][
                              str(comparison["phase"])]["reads"] for arm in ("targeted", "random")}))
    replay = {}
    for name in ("train", "r1-targeted", "r1-random", "r2-targeted", "r2-random", "final"):
        path = folder(name).with_name(folder(name).name+"-replay")/"verification.json"
        if path.exists():
            replay[name] = read(path)
    result = dict(schema="fetch-two-round-review-v1",
                  selections=train["selection"], generation_rules=train["generation_rules"],
                  curve=curve, batches=batches, comparisons=comparisons,
                  superseded=read(r/"phase4-0-superseded/assessment.json"),
                  final=final, release=release, replay=replay,
                  conclusion="Measures targeted-versus-random evidence efficiency on controlled-placement "
                             "faults; candidate is opt-in research evidence, not a default-controller change")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"summary.json", result)
    max_gain = max(1, *(max(p["targeted"], p["random"]) for p in curve))
    points = {}
    for arm in ("targeted", "random"):
        points[arm] = " ".join(f"{120+480*(p['round']-1)},{240-180*p[arm]/max_gain:.2f}" for p in curve)
    image = Image.new("RGB", (900, 360), "#19242d")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 20)
    except OSError:
        font = ImageFont.load_default()
    draw.line((110, 290, 840, 290), fill="#81909b", width=2)
    draw.line((110, 30, 110, 290), fill="#81909b", width=2)
    draw.text((65, 285), "0", font=font, fill="#b7c6d2")
    draw.text((45, 35), str(max_gain), font=font, fill="#b7c6d2")
    for arm, color in (("targeted", "#63d7b0"), ("random", "#f3b765")):
        coordinates = [(150+600*(p["round"]-1), 280-220*p[arm]/max_gain) for p in curve]
        draw.line(coordinates, fill=color, width=4)
        for p, (x, y) in zip(curve, coordinates):
            draw.ellipse((x-8, y-8, x+8, y+8), fill=color)
            draw.text((x+16, y-20), str(p[arm]), font=font, fill=color)
            draw.text((x-30, 315), f'第 {p["round"]} 轮 · {p["cumulative_budget"]}', font=font, fill="#b7c6d2")
    draw.text((130, 8), "绿色：定向    黄色：随机", font=font, fill="#e5edf3")
    image.save(out/"curve.png")
    rows = []
    for p in curve:
        rows.append("<tr>"+"".join(map(lambda x: f"<td>{x}</td>", [
            p["round"], p["cumulative_budget"], p["targeted"], p["random"],
            p["targeted_controlled"], p["random_controlled"],
            p["trials"]["targeted"], p["trials"]["random"],
            p["reads"]["targeted"], p["reads"]["random"]]))+"</tr>")
    cards = []
    for name, b in batches.items():
        candidate = b["rule"]["candidate"]
        phase = str(1 if b["round"] == 1 else 0)
        phase = "38" if b["round"] == 1 else "0"
        metric = b["metrics"][candidate][phase]
        cards.append(f"<section><h3>{escape(name)}</h3><p>候选 <code>{escape(candidate)}</code> · "
                     f"{phase} ms 受控放置 {metric['controlled']}/{metric['n']} · 挽回 {metric['gained']} · "
                     f"退化 {metric['lost']+metric['original_lost']}</p><p>原始 {b['costs']['original']} 次，"
                     f"验证 {b['costs']['verification']} 次，含原始共 {b['costs']['total']} 次物理执行</p>"
                     f"<p>验证 {metric['trials']} 次 · 回读 {metric['reads']} 次</p></section>")
    final_text = "未打开最终测试"
    if final:
        candidate = final["rule"]["candidate"]
        final_text = "；".join(f"{phase} ms：{candidate} {final['metrics'][candidate][str(phase)]['controlled']}/80，"
                              f"挽回 {final['metrics'][candidate][str(phase)]['gained']}" for phase in (0, 38))
    html = f"""<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>机械臂 Harness 4.0 · 两轮定向改进</title><style>
body{{font:16px/1.65 system-ui,'Microsoft YaHei',sans-serif;max-width:1180px;margin:28px auto;padding:0 20px;background:#10161b;color:#e5edf3}}
h1,h2{{line-height:1.25}}section{{background:#19242d;border:1px solid #344958;border-radius:12px;padding:14px 18px;margin:14px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:12px}}table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{padding:8px;border-bottom:1px solid #344958;text-align:right}}td:first-child,th:first-child{{text-align:left}}code{{color:#a9d8ff}}.targeted{{stroke:#63d7b0}}.random{{stroke:#f3b765}}.note{{color:#b7c6d2}}img.curve{{display:block;width:100%;max-width:900px;background:#19242d;border-radius:12px}}a{{color:#9fd2ff}}
</style><h1>机械臂 Harness 4.0 · 两轮定向改进</h1>
<p>每轮每臂 80 题；第一轮每臂预算 160，第二轮每臂预算 240（含原始重复与最多两次验证）。比较定向与随机参数分配在相同预算下带来的受控放置挽回。</p>
<section><h2>累计预算—候选挽回</h2><svg viewBox="0 0 680 290" role=img aria-label="两轮定向和随机挽回曲线">
<line x1=90 y1=240 x2=640 y2=240 stroke=#81909b/><line x1=90 y1=35 x2=90 y2=240 stroke=#81909b/>
<text x=20 y=245 fill=#b7c6d2>0</text><text x=20 y=45 fill=#b7c6d2>{max_gain}</text>
<text x=110 y=272 fill=#b7c6d2>第 1 轮 · 160</text><text x=510 y=272 fill=#b7c6d2>第 2 轮 · 400</text>
<polyline class=targeted fill=none stroke-width=4 points="{points['targeted']}"/><polyline class=random fill=none stroke-width=4 points="{points['random']}"/>
{''.join(f'<circle class=targeted cx={120+480*(p["round"]-1)} cy={240-180*p["targeted"]/max_gain:.2f} r=7 fill=#63d7b0/><text x={130+480*(p["round"]-1)} y={230-180*p["targeted"]/max_gain:.2f} fill=#63d7b0>{p["targeted"]}</text>' for p in curve)}
{''.join(f'<circle class=random cx={120+480*(p["round"]-1)} cy={240-180*p["random"]/max_gain:.2f} r=7 fill=#f3b765/><text x={130+480*(p["round"]-1)} y={230-180*p["random"]/max_gain:.2f} fill=#f3b765>{p["random"]}</text>' for p in curve)}
</svg><p><b>绿色：定向；黄色：随机。</b>横轴是每臂累计声明预算，不是两组求和。</p>
<table><tr><th>轮次</th><th>每臂预算</th><th>定向挽回</th><th>随机挽回</th><th>定向受控</th><th>随机受控</th><th>定向验证</th><th>随机验证</th><th>定向回读</th><th>随机回读</th></tr>{''.join(rows)}</table></section>
<div class=grid>{''.join(cards)}</div>
<section><h2>独立最终验收</h2><p>{escape(final_text)}</p><p>决定：<code>{escape(release['action'])}</code>；最终执行计数：{release['final_runs']}。</p></section>
<section><h2>证据边界</h2><p class=note>故障参数与正常对照分别报告；受控放置要求任务成功、释放前持续夹持、对准、正常释放且没有提前触桌。计分试验含原样运行；物理重放是独立核验开销，不计入改进预算。</p><p><a href=summary.json>完整汇总 JSON</a> · <a href=../phase4-0-audit/recount.json>独立复算</a></p></section>
</html>"""
    start = html.index("<svg ")
    end = html.index("</svg>", start) + len("</svg>")
    html = html[:start] + '<img class="curve" src="curve.png" alt="两轮定向与随机受控放置挽回曲线">' + html[end:]
    (out/"overview.html").write_text(html, encoding="utf-8")
    print(out/"overview.html", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    emit(parser.parse_args().out)
