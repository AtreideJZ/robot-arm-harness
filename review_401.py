"""Generate a portable per-instance 4.0.1 comparison after independent recount."""
from pathlib import Path
import argparse
import json
from recount_401 import recount


def emit(root):
    summary = recount(root)
    data = {}
    for name, batch in summary["batches"].items():
        rows = [json.loads(x) for x in (root/name/"cases.jsonl").read_bytes().splitlines()]
        batch["cases"] = [[r["phase"],r["seed"],r["name"],r["original"]["controlled"],
                           *[r["metrics"][m] for m in batch["modes"]]] for r in rows]
        data[name] = batch
    text = PAGE.replace("DATA_JSON", json.dumps(data,ensure_ascii=True).replace("<","\\u003c"))
    with (root/"overview.html").open("x",encoding="utf8") as f:
        f.write(text)


PAGE = """<!doctype html><html lang=zh-CN><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>4.0.1 · 受控放置与验证成本</title>
<style>
*{box-sizing:border-box} body{margin:auto;padding:4vw;max-width:1040px;background:#f6f5f0;color:#142d35;font:16px/1.65 system-ui,sans-serif}
small,footer{color:#44636d}h1{font-size:clamp(24px,4vw,38px);margin:4px 0}
button{font:inherit;border:1px solid #bbc9c9;background:white;color:inherit;border-radius:7px;padding:6px 12px;cursor:pointer}
[aria-pressed=true]{background:#143f4c;color:white}nav{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:16px 0}
section{background:white;border:1px solid #d6dedc;border-radius:12px;padding:18px;margin-bottom:16px}
h2{margin:0;font-size:20px}.total{font-size:26px;font-weight:700} .grid{display:grid;grid-template-columns:repeat(20,1fr);gap:4px;margin:14px 0}
.grid button{border:0;border-radius:4px;aspect-ratio:1;padding:0;font:600 14px system-ui;color:white}
.pass{background:#8da9ae}.gain{background:#00725f}.miss{background:#ac4d2e}.grid button:focus{outline:3px solid #102c44}
p{margin:8px 0}.detail{background:#f1f6f6;border-radius:6px;padding:10px;overflow-wrap:anywhere}
b{color:#00725f}a{color:#025865} @media(max-width:700px){.grid{grid-template-columns:repeat(10,1fr)}section{padding:12px}body{font-size:15px}}
</style>
<small>ROBOT ARM LAB　 /　 4.0.1　 /　 FETCH</small>
<h1>复查后，多放稳了多少次？</h1>
<p>每组 80 题，前 40 题安排目标扰动，后 40 题正常。同一轮两组共用起点。切换回读时刻，点击方格看验证动作。</p>
<nav id="stage"><button>第一轮</button><button>第二轮</button><button>独立验收</button></nav>
<nav id="view">初诊回读 <button>写入时</button><button>38 ms</button></nav>
<p><b>＋ 挽回</b>　· 保持通过　<span style="color:#ac4d2e">× 未通过</span></p>
<main></main>
<footer>每个策略在每个视角最多执行 240 次，含 80 次原始任务。两视角和策略共享分支，整组物理执行上限为 320 次。独立重放与无扰动核对另计。重置验证的挽回不计作首次在线恢复。<br>
<a href="manifest.json">冻结协议</a>　<a href="release/assessment.json">版本决定</a>　<a href="recount.json">独立复算</a></footer>
<script>
const data=DATA_JSON;
const names={layered:'分层复查',visible_plus:'可见冲突优先',inspect_all:'全部复查'};
const actions={none:'原样复跑',dense:'密集只读',fast:'快速纠正'};
let n=2,p=0;
function buttons(id,sel,action){document.querySelectorAll('#'+id+' button').forEach((el,i)=>{
el.setAttribute('aria-pressed',String(i===sel));el.onclick=()=>{action(i);draw()}})}
function draw(){
buttons('stage',n,i=>{n=i;p=i===0?38:0});buttons('view',p===0?0:1,i=>p=i*38)
let main=document.querySelector('main');main.replaceChildren()
for(const key of (n===2?['final']:['r'+(n+1)+'-targeted','r'+(n+1)+'-random'])){
const b=data[key], [a,z]=b.modes,u=b.views[p][a],v=b.views[p][z];
const box=document.createElement('section');main.append(box)
const label=key==='final'?'最终批':key.endsWith('random')?'随机组':'定向组'
box.innerHTML='<h2>'+label+'　'+names[a]+' → '+names[z]+'</h2>'+
'<div class=total>'+u.controlled+' → '+v.controlled+' / 80　<b>+'+v.gained+'</b></div>'+
'<div>候选执行 '+(80+v.trials)+' / 240　回读 '+u.reads+' → '+v.reads+'　退化 '+v.lost+'</div>'+
'<div class=grid></div><div class=detail></div><small>两视角合计物理执行 '+b.physical+' / 320　扰动前停止 '+b.unexposed.length+'　<a href="'+key+'/verification.json">逐组判分</a></small>'
let first=null
for(const [phase,seed,name,raw,old,now] of b.cases){
if(phase!==p)continue
let el=document.createElement('button'),gain=now.controlled&&!old.controlled
el.className=gain?'gain':now.controlled?'pass':'miss'
el.innerText=gain?'＋':now.controlled?'·':'×';el.title=seed+' '+name
el.setAttribute('aria-label',el.title+' '+el.innerText)
let show=x=>x?'通过':'未通过'
el.onclick=()=>box.querySelector('.detail').innerText='起点 '+seed+' · '+(name==='clean'?'正常':name)+'　原回合'+show(raw)+'，对照'+show(old.controlled)+'，候选'+show(now.controlled)+'。候选动作为'+now.steps.map(a=>actions[a]).join(' → ')+'，回读 '+now.reads+' 次。'
box.querySelector('.grid').append(el);if(!first)first=el
}
first.click()
}}
draw()
</script></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    emit(parser.parse_args().root)
