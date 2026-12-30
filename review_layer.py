"""Offline comparison of visible evidence, decisions and the independent contact grader."""
import argparse
import json
from pathlib import Path
from blind_data import RESULTS, encode, require, sha

PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>哪些冲突值得复查 · 3.6.8</title>
<style>
*{box-sizing:border-box}body{background:#f3f6f4;color:#14343f;margin:auto;max-width:1050px;padding:24px 20px;
font:16px/1.58 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header,nav,.row{display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap}
header{font-size:13px;font-weight:bold;letter-spacing:1px;color:#10665a}header span{background:#ffe9d4;color:#7f3a11;border-radius:20px;padding:5px 12px}
h1{margin:12px 0 4px;font-size:clamp(25px,4vw,36px);line-height:1.3}p{margin:5px 0 12px}h2{margin:0;font-size:19px}
section{padding:20px;margin:16px 0;border:1px solid #dae3e0;background:white;border-radius:15px}
nav{justify-content:flex-start;margin:12px 0}
button,select{font:inherit;color:#184653;background:#f4f7f6;border:1px solid #c6d5d4;border-radius:8px;cursor:pointer;max-width:100%;padding:7px 11px;font-size:14px}
button:hover,button.on{background:#144655;color:white}
small,footer{font-size:14px;color:#52676c}b,a{color:#00675e}
#heat{display:grid;grid-template-columns:100px repeat(4,1fr);text-align:center;gap:6px;align-items:center;margin:10px 0}
#heat button{border:none;font-weight:600;color:#245051;background:#ebf0f2}#heat button.rescue{background:#d1efe3;color:#006053}
#heat button.miss{background:#ffdeca;color:#8a3812}#heat button.on,#heat button:hover{outline:2px solid #153d49;outline-offset:1px}
aside{background:#fff1e2;color:#763e17;border-radius:9px;padding:10px 12px;margin:10px 0}
#evidence{font-size:15px;padding:10px 12px;background:#e9f5ef;border-radius:9px;margin-top:12px}
table{border-collapse:collapse;width:100%;font-size:15px;margin:10px 0}td,th{border-bottom:1px solid #e2eae6;padding:7px 5px;text-align:right}
td:first-child,th:first-child{text-align:left}tr.focus{background:#e1f4ec;color:#025e51;font-weight:bold}
i{display:inline-block;border-radius:4px;font-style:normal;min-width:23px;text-align:center;margin:0 2px;background:#d6f0e6;color:#065344}
i.bad{background:#ffdeca;color:#933616}
@media(max-width:650px){body{padding:16px 9px}section{padding:12px}td,th{padding:7px 2px;font-size:12px}button,select{padding:6px 8px;font-size:13px}
#heat{grid-template-columns:64px repeat(4,1fr);font-size:13px;gap:5px}#heat button{padding:7px 1px;font-size:12px}
i{min-width:14px;margin:0 1px}#actions td:nth-child(2){max-width:85px}small{font-size:13px}}
</style>
<header>ROBOT ARM LAB　/　3.6.8<span>未通过独立验收 · 保留原版</span></header>
<h1>同样是冲突，哪些值得复查？</h1>
<p>按冲突层分流后，发送前改写多挽回 64 条。三组较轻的执行器目标改写仍漏掉 48 条。</p>
<div class="row"><b>初诊读取目标的时刻</b><select id="phase" aria-label="回读时刻"><option value="38">第 38 ms</option><option value="0">写入时</option></select></div>
<section><h2>第 66 步 · 改写时机与强度</h2>
<small>行是步内改写时间，列是目标相对当前位置的增量。点击格子查看具体决策。两项均为事后分组信息。</small>
<div id="heat"></div>
<small>每格 16 个起点。橙色表示分层漏判，绿色表示复查挽回，灰色表示原本已合格或沿用停机流程。</small></section>
<section><div class="row"><h2>逐条复核</h2><select id="seed" aria-label="起点"></select></div>
<nav id="jump"></nav><select id="pick" aria-label="实验条件"></select>
<div id="evidence"></div>
<table><thead><tr><th>策略</th><th>重跑顺序</th><th>末段接触指数量</th><th>受控放置</th></tr></thead><tbody id="actions"></tbody></table>
<aside id="explain"></aside>
<small>箭头两侧是两次重置后的验证。最后 10 ms 每格 2 ms，接触只供离线评分。横线表示未执行到该点。</small></section>
<section><div class="row"><h2>放置质量与开销</h2><select id="scope" aria-label="分组"><option value="opened">已张爪</option><option value="all">全部条件</option><option value="repeat">重复条件</option><option value="send_new">新发送强度</option><option value="target_new">新目标改写</option><option value="lost">已张爪但夹持中断</option></select></div>
<table><thead><tr><th>策略</th><th>受控放置</th><th>验证次数</th><th>回读次数</th></tr></thead><tbody id="stats"></tbody></table>
<p id="cost"></p><small>“可见冲突优先”对两层已定位冲突都复查，未定位时按开度补查。“分层”仅对发送冲突无条件复查。</small></section>
<footer>16 个新起点 · 576 条条件 · 两种初诊共享仿真　
<a href="../phase3-6-8-check/verification.json">判分</a> · <a href="../phase3-6-8-audit/recount.json">复算</a></footer>
<script>
const D=__DATA__, $=s=>document.querySelector(s), ph=$('#phase'),seed=$('#seed'),pick=$('#pick'),scope=$('#scope'),
names={legacy:'原按需',selective:'只看开度',conflict:'见冲突就查',layered:'分层',visible_plus:'可见冲突优先',inspect_all:'全部复查'},
act={none:'原样',dense:'密集只读',fast:'快速纠正',target:'原时点纠正',send:'发送校验'},
layer={send:'发送前冲突',target:'目标冲突',no_signal:'未见冲突',unknown:'证据不足'};
for(const k in D.rows)seed.add(new Option('起点 '+k,k));
for(const [k,f] of Object.entries(D.fixtures))pick.add(new Option('at' in f?'第 '+f.step+' 步 · '+f.at+' ms · 目标增量 '+(f.strength||1):'before' in f?'第 '+f.step+' 步 · 发送值 '+f.before:k==='clean'?'正常释放':'低摩擦',k));
for(const [k,label] of Object.entries({send3:'发送挽回',buffer4:'旧反例',t14v12:'目标漏判',s66t34:'仍夹稳',t6v12:'目标挽回',slide:'低摩擦'})){
 const b=document.createElement('button');b.textContent=label;b.dataset.k=k;b.onclick=()=>{pick.value=k;draw()};$('#jump').append(b)}
function heat(){
 const h=$('#heat');h.innerHTML='<b>时间</b>'+[.006,.012,.035,.100].map(v=>'<b>'+v.toFixed(3)+'</b>').join('');
 for(const t of [6,14,24,30,34]){
  h.insertAdjacentHTML('beforeend','<b>'+t+' ms</b>');
  for(const s of [6,12,35,100]){
   const k='t'+t+'v'+s,b=document.createElement('button'),rs=Object.values(D.rows).map(g=>g[k][ph.value]),
   miss=rs.filter(v=>!v.m.layered.controlled&&v.m.inspect_all.controlled).length,
   gain=rs.filter(v=>!v.m.legacy.controlled&&v.m.layered.controlled).length;
   b.className=(miss?'miss':gain?'rescue':'')+(pick.value===k?' on':'');
   b.textContent=miss?'漏 '+miss:gain?'挽回 '+gain:rs[0].mm===null?'停机流程':'已合格';
   b.onclick=()=>{pick.value=k;draw()};h.append(b)
  }
 }
}
function draw(){
 const r=D.rows[seed.value][pick.value][ph.value],v=r.m,l=v.layered;
 heat();document.querySelectorAll('#jump button').forEach(b=>b.classList.toggle('on',b.dataset.k===pick.value));
 $('#evidence').textContent=layer[r.layer]+'　/　'+(r.mm===null?'沿用原流程':'两指平均位置 '+r.mm.toFixed(3)+' mm　/　阈值 '+D.cut.toFixed(3)+' mm');
 $('#actions').innerHTML=Object.entries(names).map(([m,n])=>'<tr class="'+(m==='layered'?'focus':'')+'"><td>'+n+'</td><td>'+v[m].steps.map(a=>act[a]).join(' → ')+'</td><td>'+[0,1,2,3,4].map(i=>'<i class="'+(v[m].contacts[i]===2?'':'bad')+'">'+(v[m].contacts[i]??'—')+'</i>').join('')+'</td><td>'+(v[m].controlled?'通过':'未通过')+'</td></tr>').join('');
 $('#explain').textContent=r.mm===null?'未进入已张爪复查，各组沿用原流程。':!l.controlled&&v.inspect_all.controlled?
 (r.layer==='target'?'已经看到目标冲突，但开度低于阈值，分层策略跳过了纠正。':'初诊未看到目标改写，开度也没有触发密集取证。') :
 l.controlled&&!v.selective.controlled?'发送证据触发校验，补上了只看开度时漏掉的问题。':l.controlled&&!v.legacy.controlled?'本次分层复查恢复了受控放置。':'原流程已经满足严格标准。';
 const t=D.metrics[scope.value][ph.value],a=t.layered,f=t.inspect_all;
 $('#stats').innerHTML=Object.entries(names).map(([m,n])=>'<tr class="'+(m==='layered'?'focus':'')+'"><td>'+n+'</td><td>'+t[m].controlled+'/'+t[m].n+'</td><td>'+t[m].trials+'</td><td>'+t[m].reads.toLocaleString()+'</td></tr>').join('');
 $('#cost').textContent='相比全部复查，分层策略少做 '+(f.trials-a.trials)+' 次验证，少读 '+(f.reads-a.reads).toLocaleString()+' 次目标，'+(a.behind?'少通过 '+a.behind+' 条。':'放置成绩相同。')
}
ph.onchange=pick.onchange=seed.onchange=scope.onchange=draw;pick.value='t14v12';draw()
</script></html>"""


def build(out):
    root=RESULTS/"phase3-6-8-check"
    v=json.loads((root/"verification.json").read_bytes())
    require(sha(root/"cases.jsonl")==v["cases"] and sha(root/"design.json")==v["design"],"changed record")
    d=json.loads((root/"design.json").read_bytes())
    rows={}
    for r in map(json.loads,(root/"cases.jsonl").read_bytes().splitlines()):
        x=rows.setdefault(str(r["seed"]),{}).setdefault(r["name"],{})
        x[str(r["phase"])]=dict(mm=r["mm"],layer=r["input"]["finding"],m={
            k:{a:t[a] for a in ("controlled","contacts","steps")} for k,t in r["metrics"].items()})
    data=dict(metrics=v["metrics"],fixtures=d["fixtures"],cut=d["model"]["threshold"],rows=rows)
    out.mkdir(parents=True,exist_ok=False)
    (out/"overview.html").write_text(PAGE.replace("__DATA__",encode(data).replace("<",r"\u003c")),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    build(p.parse_args().out)
