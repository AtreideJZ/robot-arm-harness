"""3.6.7. Offline release window comparison. Slider never regrades a physical trial."""
import argparse
import json
from pathlib import Path
from blind_data import RESULTS, encode, require, sha

PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>释放前的 10 毫秒 · 机械臂 3.6.7</title>
<style>
*{box-sizing:border-box}body{font:16px/1.58 "Segoe UI","Microsoft YaHei",sans-serif;color:#153644;background:#f2f5f4;
max-width:1030px;margin:auto;padding:24px 18px 40px;font-variant-numeric:tabular-nums}
header,.row,nav{display:flex;align-items:center;flex-wrap:wrap;justify-content:space-between;gap:8px}
header{font-size:13px;font-weight:bold;letter-spacing:1px;color:#0c7269}header span{color:#785023;background:#fae9d1;border-radius:20px;padding:5px 12px}
h1{margin:10px 0 0;font-size:clamp(25px,4vw,36px)}h2{font-size:19px;margin:0}p{margin:5px 0 12px}
section{margin:16px 0;padding:20px;border:1px solid #dce5e2;border-radius:15px;background:white}
nav{justify-content:flex-start;margin:12px 0}
button,select{font:inherit;font-size:14px;color:#174552;background:#f5f8f7;border:1px solid #becfce;max-width:100%;padding:6px 10px;border-radius:7px;cursor:pointer}
button:hover,.on{background:#124659;color:white}small,footer{color:#50696f;font-size:14px}
b,a{color:#00665f}#read{padding:9px 12px;background:#eaf6f2;border-radius:9px}
.line{display:grid;grid-template-columns:128px repeat(5,1fr) 118px;align-items:center;gap:6px;margin:7px 0}
.line i{font-style:normal;text-align:center;padding:6px 0;border-radius:6px;background:#d5efe7;color:#00564e;font-weight:600}
.line i.bad{background:#ffe0d3;color:#943420}.line em{font:inherit;text-align:center;font-size:13px}
.line strong{text-align:right;font-size:14px}aside{background:#fff3e2;padding:11px 14px;margin:10px 0;border-radius:8px;color:#753c12}
#track{width:100%;accent-color:#007568}#stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:8px 0}
#stats div{background:#edf3f5;padding:10px 15px;border-radius:9px}#stats b{display:block;font-size:22px}
table{border-collapse:collapse;width:100%;margin:10px 0}th,td{text-align:right;font-size:15px;border-bottom:1px solid #dce6e6;padding:7px 4px}
th:first-child,td:first-child{text-align:left}.focus{background:#def3ec;color:#075850;font-weight:bold}
@media(max-width:680px){body{padding:15px 9px}section{padding:12px}.line{grid-template-columns:70px repeat(5,1fr) 62px;gap:3px;font-size:12px}
.line strong,.line em{font-size:11px}#stats{grid-template-columns:repeat(2,1fr)}th,td{font-size:12px;padding:6px 2px}nav{gap:5px}button,select{font-size:13px;padding:6px}}
</style>
<header>ROBOT ARM LAB　/　3.6.7<span>实验候选 · 默认策略未变</span></header>
<h1>方块放到了，释放前还夹稳吗？</h1>
<p>每格是一个 2 ms 物理积分点。绿色表示两指接触，橙色表示夹持不足。接触数只供事后判分。</p>
<section><div class="row"><h2>释放前最后 10 ms</h2><select id="phase" aria-label="初诊时刻"><option value="38">第 38 ms 回读</option><option value="0">写入时回读</option></select></div>
<nav id="example"></nav><div class="row"><select id="seed" aria-label="起点"></select><select id="pick" aria-label="条件"></select></div>
<p id="read"></p><div id="grid"></div><aside id="story"></aside>
<small>表头时间从第 66 步开始计算。每行显示该策略最后一次重跑的接触记录。未到达的积分点用横线表示。</small></section>
<section><div class="row"><h2>只改开度阈值，能消除漏判吗？</h2><button id="reset">恢复实验阈值</button></div>
<p>试着调到 <button id="lower">25.350 mm</button>，再对比上面的“漏判”和“仍夹稳”。</p>
<div class="row"><small>24 mm</small><b id="cut"></b><small>30 mm</small></div>
<input id="track" type="range" min="24" max="30" step="0.001" aria-label="试算阈值">
<div id="stats"></div><small>仅对 290 条已张爪记录离线重算分类。下方策略成绩使用冻结阈值，滑杆不会改变仿真或策略成绩。</small></section>
<section><div class="row"><h2>策略实测</h2><select id="scope" aria-label="评测范围"><option value="opened">已张爪组</option><option value="lost">失去夹持组</option><option value="all">全部条件</option><option value="buffer">发送前改写组</option></select></div>
<table><thead><tr><th>策略</th><th>受控放置</th><th>验证次数</th><th>回读次数</th></tr></thead><tbody></tbody></table>
<small>每条最多两轮。原时点在每步 0 和 38 ms 检查，快速纠正每 2 ms 检查。若定位到发送冲突，两组均校验发送指令。</small></section>
<footer>16 个独立起点 · 384 条仿真条件 · 两种初诊共用原轨迹　
<a href="../phase3-6-7-check/verification.json">判分</a> · <a href="../phase3-6-7-audit/recount.json">复算</a></footer>
<script>
const D=__DATA__, $=s=>document.querySelector(s),pick=$('#pick'),seed=$('#seed'),ph=$('#phase'),scope=$('#scope'),
labels={legacy:'原按需',conflict:'见冲突就查',routine:'按开度＋原时点',selective:'按开度＋快速',inspect_all:'全部复查'},
acts={none:'原样复跑',send:'发送校验',target:'原时点纠正',dense:'密集只读',fast:'快速纠正'};
for(const k in D.rows)seed.add(new Option('起点 '+k,k));
for(const [k,f] of Object.entries(D.fixtures))pick.add(new Option('at' in f?'第 '+f.step+' 步 · '+f.at+' ms 改写目标':'before' in f?'第 '+f.step+' 步 · 发送前改写为 '+f.before:k==='clean'?'正常释放':'低摩擦',k));
for(const [k,label] of Object.entries({s66t30:'最后两格失去接触',s66t32:'最后 2 ms',s66t34:'仍夹稳',buffer4:'漏判',buffer8:'发送校验',clean:'正常'})){
 const b=document.createElement('button');b.textContent=label;b.dataset.k=k;b.onclick=()=>{pick.value=k;draw()};$('#example').append(b)
}
function draw(){
 const k=pick.value,r=D.rows[seed.value][k],t=r[ph.value],v=t.selective;
 document.querySelectorAll('#example button').forEach(b=>b.classList.toggle('on',b.dataset.k===k));
 $('#read').textContent=r.mm===null?'未进入静默张爪复查，沿用旧流程。':'第 66 步末两指平均位置 '+r.mm.toFixed(3)+' mm　·　冻结阈值 '+D.cut.toFixed(3)+' mm　·　'+(r.mm>=D.cut?'触发复查':'未触发开度复查');
 $('#grid').innerHTML='<div class="line"><small>接触指数量</small>'+[32,34,36,38,40].map(x=>'<em>'+x+' ms</em>').join('')+'<em>严格判分</em></div>'+
 Object.entries(labels).map(([m,n])=>'<div class="line"><span>'+n+'</span>'+[0,1,2,3,4].map(i=>{
 const x=t[m].contacts[i];return '<i class="'+(x===2?'':'bad')+'">'+(x??'—')+'</i>'}).join('')+'<strong>'+(t[m].controlled?'通过':'未通过')+'</strong></div>').join('');
 const note=r.mm===null?'原流程处理停机或开爪延迟。':!v.controlled?'开度没有越过阈值，实际已失去双指夹持。比较“见冲突就查”一行。':
 !t.legacy.controlled?'这次重跑满足了严格放置标准。':'原按需策略已通过。';
 $('#story').textContent='按开度＋快速　'+v.steps.map(a=>acts[a]).join(' → ')+'。'+note;
 const table=D.metrics[scope.value][ph.value].arms;
 $('tbody').innerHTML=Object.entries(labels).map(([m,n])=>'<tr class="'+(m==='selective'?'focus':'')+'"><td>'+n+'</td><td>'+table[m].controlled+'/'+table[m].n+'</td><td>'+table[m].trials+'</td><td>'+table[m].reads.toLocaleString()+'</td></tr>').join('')
}
function estimate(c){
 const count=[0,0,0,0];
 for(const g of Object.values(D.rows))for(const r of Object.values(g))if(r.mm!==null)count[(r.stable?2:0)+(r.mm>=c?0:1)]++;
 $('#cut').textContent=c.toFixed(3)+' mm';
 $('#stats').innerHTML=['正确检出','漏判','误报','正确放行'].map((n,i)=>'<div><small>'+n+'</small><b>'+count[i]+'</b></div>').join('')
}
const track=$('#track');track.oninput=()=>estimate(+track.value);
$('#reset').onclick=()=>{track.value=D.cut;estimate(D.cut)};
$('#lower').onclick=()=>{track.value=25.35;estimate(25.35)};
pick.onchange=seed.onchange=ph.onchange=scope.onchange=draw;
pick.value='s66t30';draw();$('#reset').click()
</script></html>"""


def build(out):
    folder=RESULTS/"phase3-6-7-check"
    v=json.loads((folder/"verification.json").read_bytes())
    require(sha(folder/"cases.jsonl")==v["cases"] and sha(folder/"design.json")==v["design"],"record drift")
    d=json.loads((folder/"design.json").read_bytes())
    rows={}
    for r in map(json.loads,(folder/"cases.jsonl").read_bytes().splitlines()):
        group=rows.setdefault(str(r["seed"]),{})
        case=group.setdefault(r["name"],dict(mm=r["mm"],stable=r["original"]["stable"]))
        case[str(r["phase"])]={m:{k:t[k] for k in ("steps","contacts","controlled")} for m,t in r["metrics"].items()}
    data=dict(rows=rows,metrics=v["metrics"],fixtures=d["fixtures"],cut=d["model"]["threshold"])
    out.mkdir(parents=True,exist_ok=False)
    (out/"overview.html").write_text(PAGE.replace("__DATA__",encode(data).replace("<",r"\u003c")),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    build(p.parse_args().out)
