"""Self-contained decision replay from sealed 3.6.5 records."""
import argparse
import json
from pathlib import Path
from blind_data import RESULTS, encode, require, sha

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>一条经验的独立验收 · 机械臂 3.6.5</title>
<style>
*{box-sizing:border-box}body{background:#f2f4f2;color:#172e39;margin:auto;padding:28px 20px 44px;
max-width:1080px;font:16px/1.6 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header,.row,nav{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px}
small,b,th{font-size:13px;letter-spacing:.03em}small{color:#52666e}b{color:#08635d}
header span{font-size:14px;font-weight:bold;color:#90400d;background:#fbe8d4;padding:4px 12px;border-radius:16px}
h1{margin:12px 0 4px;line-height:1.3;font-size:clamp(24px,4vw,36px)}h2{font-size:20px;margin:0}
p{margin:6px 0 12px}section{padding:20px;background:white;margin-top:18px;border-radius:16px;border:1px solid #dfe7e5}
button,select{background:#f5f7f7;border:1px solid #c7d4d3;border-radius:8px;padding:8px 11px;
color:#153e4b;font:inherit;font-size:14px;cursor:pointer;max-width:100%}button:hover,button.on{background:#114c59;color:white}
nav{justify-content:flex-start;margin:12px 0}table{width:100%;border-collapse:collapse;margin:12px 0;font-size:15px}
td,th{text-align:right;padding:8px;border-bottom:1px solid #e7eceb}td:first-child,th:first-child{text-align:left}
tr.on,.call{background:#e4f4ed;color:#095650;font-weight:600}.call{padding:12px 14px;border-radius:9px;font-size:15px}
#bar{height:12px;background:#e6ecef;position:relative;border-radius:6px;margin:20px 0 6px}
#bar span{position:absolute;top:0;height:100%;background:#68c4ae}
#marker{position:absolute;top:-6px;height:24px;background:#122e3e;width:4px;border-radius:4px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:16px 0}
article{background:#f4f6f8;padding:14px;border-radius:10px}article:last-child{background:#e4f4ed}
strong{display:block;margin:8px 0;font-size:18px}#info{margin-top:10px}
footer{padding-top:18px;color:#546970;font-size:14px}a{color:#096962}#scope{display:flex;gap:5px;flex-wrap:wrap}
@media(max-width:680px){body{padding:18px 10px}section{padding:12px}.grid{grid-template-columns:1fr;gap:6px}
td,th{font-size:12px;padding:7px 2px}button{padding:6px 9px}strong{font-size:16px;margin:4px 0}}
</style><header><b>ROBOT ARM LAB　/　3.6.5</b><span>保留 3.6.4 按需策略</span></header>
<h1>同样的夹指变化，都要加速吗？</h1>
<p>从 36 个历史起点学到一条经验，在 16 个新起点上检验。先对照下面两条 8.4 mm 的记录，再看整体代价。</p>
<div class="row"><b>初诊读取执行器目标的时刻</b><div>
<button id="p38" onclick="setPhase(38)">第 38 ms</button> <button id="p0" onclick="setPhase(0)">写入时</button></div></div>
<section><div class="row"><h2>逐条看决策</h2><select id="pick" aria-label="仿真条件"></select></div>
<nav id="examples"></nav><b id="info"></b>
<div id="meter"><div id="bar"><span></span><i id="marker"></i></div>
<div class="row"><small>−2 mm</small><small>绿色区间为 5.1 ~ 24.6 mm</small><small>32 mm</small></div></div>
<div id="cards" class="grid"></div><div id="note" class="call"></div>
<small>每个箭头表示重置后再验证一次。原时点纠正在每步 0、38 ms 检查，快速纠正每 2 ms 检查。扰动名称和注入时间仅供事后复盘。</small></section>
<section><div class="row"><h2>放置质量与验证开销</h2><div id="scope"></div></div>
<table><thead><tr><th>策略</th><th>受控放置</th><th>验证</th><th>回读</th><th>累计秒</th></tr></thead><tbody></tbody></table>
<div class="call" id="trade"></div><small>该表按时机分组，逐条选择不改变表格。时间为验证分支运行耗时之和，含共享分支，排除共同初诊。两种初诊时刻使用相同轨迹。</small>
</section><footer>均为本地仿真。夹指变化取冲突前一步至末次观测的两指平均位置差，按 0.1 mm 取整。
<a href="../phase3-6-5-check/memory/candidate.json">候选版本</a> ·
<a href="../phase3-6-5-check/verification.json">判分</a> · <a href="../phase3-6-5-audit/recount.json">复算</a></footer>
<script>
const data=__DATA__, $=s=>document.querySelector(s), names={empty:'空经验',adaptive:'原按需',direct_quality:'直接＋质检',direct_adaptive:'直接＋按需',learned:'经验候选'},
acts={none:'原样复跑',target:'原时点纠正',fast:'快速纠正',dense:'密集只读',send:'发送校验'},
labels={target:'目标冲突',send:'发送冲突',no_signal:'未发现异常',unknown:'证据不足'},
scopes={all:'全部',known:'旧条件',novel:'新时机'};
let phase=38, scope='all', idx=0;
const pick=$('#pick'), buttons=[['pulse63','① 8.4 mm · 省下一轮'],['near61','② 8.4 mm · 多读了'],['early63','高于上限'],['later65','低于下限'],['slide','证据不足']];
for(const [i,r] of data.rows.entries())pick.add(new Option(r.seed+' · '+r.name,i));
pick.onchange=()=>{idx=+pick.value;draw()};
for(const [name,title] of buttons){
 const btn=document.createElement('button');btn.textContent=title;
 const id=data.rows.findIndex(r=>r.seed===6100001&&r.name===name);
 btn.onclick=()=>{idx=id;draw()};btn.dataset.idx=id;$('#examples').append(btn)
}
for(const k in scopes){const b=document.createElement('button');b.textContent=scopes[k];b.dataset.k=k;
 b.onclick=()=>{scope=k;draw()};$('#scope').append(b)}
function setPhase(n){phase=n;draw()}
function draw(){
 const r=data.rows[idx], q=r[phase], m=q.m, l=m.learned,a=m.adaptive,f=data.fixtures[r.name];
 pick.value=idx;
 for(const p of [0,38])$('#p'+p).classList.toggle('on',p===phase);
 for(const b of document.querySelectorAll('#examples button'))b.classList.toggle('on',+b.dataset.idx===idx);
 for(const b of document.querySelectorAll('#scope button'))b.classList.toggle('on',b.dataset.k===scope);
 const txt=f.step?'第 '+f.step+' 步'+('at' in f?' · '+f.at+' ms 改写目标':('before' in f?' · 发送前改写':' · 降低摩擦')):'无扰动';
 $('#info').textContent=(r.novel?'新时机':'旧条件')+'　'+txt+'　/　'+labels[q.finding]+(q.delta===null?'':'　/　平均变化 '+(q.delta/10).toFixed(1)+' mm');
 $('#meter').hidden=q.delta===null;
 $('#bar span').style.left=(7.1/34*100)+'%';$('#bar span').style.width=(19.5/34*100)+'%';
 $('#marker').style.left=Math.max(0,Math.min(100,(q.delta/10+2)/34*100))+'%';
 $('#cards').innerHTML=['adaptive','direct_adaptive','learned'].map(k=>'<article><b>'+names[k]+'</b><strong>'+
 m[k].steps.map(t=>acts[t]).join(' → ')+'</strong>'+(m[k].controlled?'受控放置':'未通过')+' · '+m[k].reads+' 次回读</article>').join('');
 $('#note').textContent=!l.controlled?'密集采样仍没有目标冲突证据，保留未知。':l.steps.length<a.steps.length?
 '经验命中。原时点纠正后仍未通过，候选第一轮就快速纠正，少跑了一轮。':
 l.reads>a.reads?'多余的加速。原时点已经足够，经验多用了 '+(l.reads-a.reads)+' 次回读。':
 l.steps[0]==='target'&&l.steps.length>1?'经验漏判。首轮未通过，第二轮根据实际纠正记录加速，才完成放置。':
 l.steps[0]==='dense'?'初诊未定位冲突。密集只读发现差异后，第二轮才开启快速纠正。':
 l.steps.length>1?'原样复跑提前触桌，质检触发第二次验证。':'候选和原按需策略选择相同。';
 const t=data.metrics[scope][phase],v=t.learned,ref=t.adaptive;
 $('tbody').innerHTML=Object.entries(names).map(([k,n])=>'<tr class="'+(k==='learned'?'on':'')+'"><td>'+n+'</td><td>'+t[k].controlled+'/'+t[k].n+'</td><td>'+t[k].trials+'</td><td>'+t[k].reads.toLocaleString()+'</td><td>'+(t[k].ns/1e9).toFixed(2)+'</td></tr>').join('');
 const diff=(x,u)=>!x?u+'相同':(x>0?'多':'少')+Math.abs(x).toLocaleString()+' 次'+u;
 $('#trade').textContent='与原按需策略相比，受控放置数相同，'+diff(v.trials-ref.trials,'验证')+'，'+diff(v.reads-ref.reads,'回读')+'。';
}
$('#examples button').click()
</script></html>"""


def build(folder,out):
    report = json.loads((folder/"verification.json").read_bytes())
    require(sha(folder/"cases.jsonl")==report["cases"] and sha(folder/"design.json")==report["design"],
            "changed results")
    d = json.loads((folder/"design.json").read_bytes())
    rows = {}
    for r in map(json.loads,(folder/"cases.jsonl").read_bytes().splitlines()):
        x = rows.setdefault((r["seed"],r["name"]),dict(seed=r["seed"],name=r["name"],novel=r["novel"]))
        x[str(r["phase"])] = dict(finding=r["input"]["finding"],delta=r["delta"],m={
            m:{k:v[k] for k in ("steps","controlled","reads")} for m,v in r["metrics"].items()})
    require(len(rows)==368 and report["release"]["active"]=="adaptive","unexpected edition")
    data = dict(rows=list(rows.values()),fixtures=d["fixtures"],metrics=report["metrics"])
    out.mkdir(parents=True,exist_ok=False)
    (out/"overview.html").write_text(PAGE.replace("__DATA__",encode(data).replace("<",r"\u003c")),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    build(RESULTS/"phase3-6-5-check",parser.parse_args().out)
