"""Offline 3.6.6 evidence viewer. Never used by the policy."""
import argparse
import json
from pathlib import Path
from blind_data import RESULTS, archive, encode, require, sha

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>三次 8.4 毫米 · 机械臂 3.6.6</title>
<style>
*{box-sizing:border-box}body{max-width:1060px;margin:auto;background:#f3f5f3;color:#14323c;padding:26px 20px 40px;
font:16px/1.55 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header,.line,nav{display:flex;gap:9px;flex-wrap:wrap;justify-content:space-between;align-items:center}
header{letter-spacing:1px;font-size:13px;color:#13695d;font-weight:bold}header span{background:#ffebd6;color:#874018;padding:4px 12px;border-radius:20px}
h1{font-size:clamp(24px,4vw,36px);line-height:1.3;margin:14px 0 5px}h2{font-size:19px;margin:0}p{margin:6px 0 12px}
section{margin-top:16px;background:white;border-radius:15px;padding:20px;border:1px solid #dbe3e1}
button,select{font:inherit;font-size:14px;background:#f4f7f6;border:1px solid #bfd3cf;border-radius:7px;padding:7px 10px;cursor:pointer;color:#174254;max-width:100%}
button:hover,button.on{background:#154957;color:white}nav{justify-content:flex-start;margin:14px 0}
small,footer{font-size:13px;color:#50666b}footer{margin-top:16px}a{color:#006957}
#cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
article{background:#eff4f5;border-radius:11px;padding:15px;min-width:0}article:last-child{background:#e0f4ee}
strong{display:block;font-size:19px;margin:8px 0;color:#0c655c}b{color:#095950}
svg{display:block;width:100%;font:12px 'Segoe UI','Microsoft YaHei',sans-serif;overflow:visible}
aside{background:#fdf2df;padding:12px 14px;border-radius:9px;margin-top:12px;color:#773915;font-size:15px}
table{width:100%;border-collapse:collapse;font-size:15px;margin:10px 0}td,th{text-align:right;padding:8px;border-bottom:1px solid #dfe7e7}
td:first-child,th:first-child{text-align:left}tr.focus{background:#e0f4ee;color:#105f55;font-weight:bold}
#detail{margin:12px 0}#steps{display:flex;gap:8px;flex-wrap:wrap}#steps span{background:#edf3f4;padding:8px 10px;border-radius:6px;font-size:14px}
@media(max-width:710px){body{padding:16px 10px}section{padding:12px}#cards{grid-template-columns:1fr}
article{padding:10px}svg{max-width:295px}td,th{font-size:12px;padding:6px 2px}button,select{font-size:13px;padding:6px}}
</style>
<header>ROBOT ARM LAB　/　3.6.6 <span>保留原按需策略</span></header>
<h1>三次 8.4 mm，为什么只有一次不用加速？</h1>
<p>第 38 ms 初诊。折线从冲突前一步开始，画到门禁停机。每步 40 ms，黑点标出异常所在步。</p>
<section><div class="line"><h2>看同一起点的三次下放</h2><select id="seed" aria-label="起点"></select></div>
<nav id="view"><button class="on">按实际步号看</button><button>按冲突时刻对齐</button></nav>
<div id="cards"></div>
<aside>前两次都在第 61 步发生冲突，末次变化取整后都为 8.4 mm。第二次当步就停机，第一次晚一步才停。模型没有用到这段时间差。第三次发生得更晚，联合规则选择了快速纠正。</aside>
<small>下方的步内改写毫秒来自事后记录。判断是否需要加速，依据原时点纠正和每 2 ms 纠正的配对结果。</small></section>
<section><div class="line"><h2>三种特征与两组固定对照</h2><select id="phase" aria-label="初诊时刻"><option value="38">第 38 ms 回读</option><option value="0">写入时回读</option></select></div>
<nav id="scopes"></nav><p id="caption"></p>
<table><thead><tr><th>策略</th><th>多余</th><th>漏判</th><th>受控放置</th><th>验证</th><th>回读</th></tr></thead><tbody></tbody></table>
<small>多余表示原时点已经足够却选择加速。漏判表示需要加速却先尝试了原时点纠正。第二轮可能补救，因此漏判不一定导致最终失败。</small></section>
<section><div class="line"><h2>逐条复核</h2><select id="fixture" aria-label="条件"></select></div>
<nav id="jump"></nav><p id="detail"></p><div id="steps"></div><aside id="note"></aside></section>
<footer>同一个起点用于上方三例与逐条复核，表格汇总全部 12 个起点。箭头表示从初始状态重新验证。全部为本地仿真。
<a href="../phase3-6-6-dev/verification.json">分组留出</a> · <a href="../phase3-6-6-check/verification.json">独立判分</a> ·
<a href="../phase3-6-6-audit/recount.json">复算</a></footer>
<script>
const D=__DATA__, $=s=>document.querySelector(s), seeds=$('#seed'),pick=$('#fixture'),ph=$('#phase'),
names={step:'只看步号',opening:'只看开度',joint:'联合判断',adaptive:'原按需',direct_adaptive:'直接＋按需'},
acts={target:'原时点纠正',fast:'快速纠正',none:'原样复跑',dense:'密集只读',send:'发送校验'},
groups={novel:'新组合合计',unseen_ms:'全新毫秒',recombined:'已见毫秒新步号',repeat:'已见组合',control:'对照条件',all:'全部'};
let aligned=false,scope='novel';
for(const seed in D.rows)seeds.add(new Option('起点 '+seed,seed));
for(const [k,f] of Object.entries(D.fixtures))pick.add(new Option('at' in f?'第 '+f.step+' 步 · '+f.at+' ms':({clean:'正常',slide:'低摩擦',soft64:'轻微改写',send66:'发送冲突'})[k],k));
function plot(r){
 const i=r.step, vals=r.trace, X=j=>aligned?32+106*j:28+53*(i+j-61),Y=y=>75-6*y;
 const axis=[0,4,8].map(y=>'<path d="M24 '+Y(y)+'H253" stroke="#c7d6d6"/><text x="4" y="'+(Y(y)+4)+'">'+y+'</text>').join('');
 const text=vals.map((v,j)=>'<circle r="4" fill="'+(j===1?'#132a38':'#127d69')+'" cx="'+X(j)+'" cy="'+Y(v)+'"/><text text-anchor="middle" x="'+X(j)+'" y="96">'+(aligned?['前一步','冲突','后一步'][j]:i-1+j)+'</text>').join('');
 return '<svg viewBox="0 0 270 105" role="img" aria-label="夹指变化曲线">'+axis+'<polyline points="'+vals.map((v,j)=>X(j)+','+Y(v)).join(' ')+'" fill="none" stroke="#127d69" stroke-width="3"/>'+text+'</svg>'
}
function cards(){
 const r=D.rows[seeds.value];
 $('#cards').innerHTML=['s61t32','s61t22','s63t32'].map(k=>{
  const x=r[k],v=x[38],cost=v.joint.steps.length;
  return '<article><b>第 '+x.step+' 步 · '+D.fixtures[k].at+' ms 改写</b>'+plot(x)+
   '<small>第 '+(x.step+x.trace.length-2)+' 步停机 · 变化 '+x.trace.at(-1).toFixed(3)+' mm</small><strong>'+
    (v.adaptive.steps.length===1?'原时点够用':cost===2?'漏判，第二轮补上':'首轮加速命中')+'</strong>'+v.joint.steps.map(a=>acts[a]).join(' → ')+'</article>'
 }).join('');
 document.querySelectorAll('#view button').forEach((b,i)=>b.classList.toggle('on',!!i===aligned))
}
function table(){
 const t=D.metrics[scope][ph.value],v=t.joint;
 $('#caption').textContent='共 '+v.n+' 条条件，其中 '+v.eligible+' 条进入首轮目标纠正选择。';
 $('tbody').innerHTML=Object.entries(names).map(([k,title])=>'<tr class="'+(k==='joint'?'focus':'')+'"><td>'+title+'</td><td>'+t[k].extra+'</td><td>'+t[k].miss+'</td><td>'+t[k].controlled+'/'+v.n+'</td><td>'+t[k].trials+'</td><td>'+t[k].reads.toLocaleString()+'</td></tr>').join('');
 document.querySelectorAll('#scopes button').forEach(b=>b.classList.toggle('on',b.dataset.k===scope))
}
function detail(){
 const k=pick.value,r=D.rows[seeds.value][k], t=r[ph.value],v=t.joint;
 $('#detail').textContent=seeds.value+' · '+pick.selectedOptions[0].text+'　'+(v.controlled?'受控放置':'未通过严格判分');
 $('#steps').innerHTML=Object.entries(names).map(([m,n])=>'<span><b>'+n+'</b>　'+t[m].steps.map(a=>acts[a]).join(' → ')+' · '+t[m].reads+' 次回读</span>').join('');
 $('#note').textContent=!v.controlled?(v.success?'任务已完成，但释放前最后 5 个积分点的夹持手指数为 '+r.contacts.join(' / ')+'。没有提前触桌，旧质检没有补验。':'密集只读仍未定位冲突，保留未知。'):
 v.steps[0]==='dense'?'先只读采样，发现目标冲突后补验。':v.steps.length===2?(v.steps[0]==='target'?'首轮漏判，重新快速纠正后通过。':'原样复跑提前触桌，触发质检补验。'):
 v.steps[0]==='fast'?'第一轮已选择快速纠正。':'第一轮完成，停止验证。';
}
for(const [k,n] of Object.entries(groups)){const b=document.createElement('button');b.textContent=n;b.dataset.k=k;b.onclick=()=>{scope=k;table()};$('#scopes').append(b)}
for(const [k,n] of Object.entries({s61t22:'漏判',s61t32:'无需加速',s63t32:'需要加速',s66t30:'释放前失去夹持',slide:'仍未知'})){const b=document.createElement('button');b.textContent=n;b.onclick=()=>{pick.value=k;detail()};$('#jump').append(b)}
document.querySelectorAll('#view button').forEach((b,i)=>b.onclick=()=>{aligned=!!i;cards()});
seeds.onchange=()=>{cards();detail()};pick.onchange=detail;ph.onchange=()=>{table();detail()};
pick.value='s61t22';cards();table();detail()
</script></html>"""


def build(out):
    folder=RESULTS/"phase3-6-6-check"
    report=json.loads((folder/"verification.json").read_bytes())
    require(sha(folder/"cases.jsonl")==report["cases"] and sha(folder/"design.json")==report["design"],"changed evidence")
    d=json.loads((folder/"design.json").read_bytes())
    rows={}
    for block in archive(folder/"wave0.jsonl.gz"):
        group=rows[str(block["seed"])]={}
        for k,arms in block["runs"].items():
            t=arms["none"]
            x=group[k]=dict(contacts=[p[1] for p in t["ticks"][115:120]])
            if k in ("s61t22","s61t32","s63t32"):
                step=d["fixtures"][k]["step"]
                q=[sum(v["observation"][9:11])*500 for v in t["trace"][step-1:]]
                x.update(step=step,trace=[v-q[0] for v in q])
                require(round(x["trace"][-1],1)==8.4,"case mismatch")
    for r in map(json.loads,(folder/"cases.jsonl").read_bytes().splitlines()):
        rows[str(r["seed"])][r["name"]][str(r["phase"])]={
            m:{k:v[k] for k in ("steps","success","controlled","reads")} for m,v in r["metrics"].items()}
    data=dict(rows=rows,fixtures=d["fixtures"],metrics=report["metrics"])
    out.mkdir(parents=True,exist_ok=False)
    (out/"overview.html").write_text(PAGE.replace("__DATA__",encode(data).replace("<",r"\u003c")),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    build(p.parse_args().out)
