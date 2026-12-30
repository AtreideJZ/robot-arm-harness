"""Build the offline 4.1 paired-case reader from checked archives."""
import json
import sys
from pathlib import Path
from recount_41 import read, recount


def build(root):
    audit = recount(root)
    batches = {}
    for name,b in audit["batches"].items():
        rows = []
        for r in map(json.loads,(root/name/"cases.jsonl").read_bytes().splitlines()):
            q = r["input"]
            rows.append(dict(seed=r["seed"],cell=r["name"],phase=r["phase"],mm=r["mm"],
                             symptom=q["symptom"],finding=q["finding"],contacts=r["contacts"],
                             raw=r["original"]["controlled"],steps=r["original"]["steps"],
                             metrics=r["metrics"]))
        batches[name] = dict(rows=rows,summary=b)
    with (root/"overview.html").open("x",encoding="utf8") as stream:
        stream.write(PAGE.replace("__ARCHIVE__",json.dumps(batches,ensure_ascii=False)))


PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>机械臂实验室 · 4.1 反馈与改进</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5ef;color:#153238;font:15px/1.65 system-ui,"Microsoft Yahei",sans-serif}
main{max-width:1070px;margin:auto;padding:36px 22px 70px}
small,footer,.note{color:#516a70}header{display:flex;align-items:center;gap:12px;letter-spacing:2px;font-weight:700}
header:before{content:"";width:24px;height:10px;background:#00826d}h1{font-size:clamp(24px,4vw,37px);margin:16px 0 4px;line-height:1.32}
h2{font-size:18px;margin:0 0 8px}p{margin:6px 0 15px}section{background:#fff;border:1px solid #dde5e3;border-radius:15px;padding:20px;margin-top:14px}
nav,.wrap{display:flex;flex-wrap:wrap;gap:8px}nav{margin-top:14px}
button{cursor:pointer;background:#fff;color:inherit;border:1px solid #cad6d4;font:inherit;font-weight:600;border-radius:8px;padding:6px 12px}
button[aria-pressed=true]{background:#143d43;color:white;border-color:#143d43}button:hover,button:focus-visible{outline:2px solid #056c67;outline-offset:2px}
.cols{display:grid;grid-template-columns:1.12fr 1fr;gap:14px}
table{width:100%;border-collapse:collapse;text-align:right;font-variant-numeric:tabular-nums}
td,th{padding:7px 3px;border-bottom:1px solid #e8edec}td:first-child,th:first-child{text-align:left}th{font-size:13px;color:#516a70}tr.best{color:#007763;font-weight:700;background:#ecf8f3}
.bar{background:#e7edea;border-radius:3px;display:block;height:6px;margin:4px 0 1px}.bar i{height:100%;display:block;background:#418d87;border-radius:3px}
.legend{font-size:13px;margin:12px 0}.legend span:before{content:"";display:inline-block;width:10px;height:10px;background:var(--c);margin-right:4px}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:5px;margin:10px 0 16px}
.grid button{border:none;aspect-ratio:1.22;padding:0;font:600 12px system-ui;border-radius:4px;background:var(--c);color:white}
.grid button[aria-pressed=true]{outline:2px solid #152a2e;outline-offset:2px}.steady{--c:#dce6e4}.grid .steady{color:#34555d}
.gain{--c:#00806d}.second{--c:#355eba}.miss{--c:#a44629}
#info{font-size:14px}#info strong{font-size:18px}.tick{display:inline-block;margin:3px 4px 3px 0;background:#e6f2ed;color:#036e5e;padding:3px 10px;border-radius:6px}
.tick.bad{background:#fcdfcb;color:#963e23}.links{margin-top:12px}a{color:#0b6964;margin-right:12px}
@media(max-width:760px){main{padding:20px 12px}.cols{display:block}section{padding:14px}td,th{font-size:12px;padding:6px 2px}
button{font-size:13px;padding:6px 9px}.grid{grid-template-columns:repeat(10,1fr);gap:4px}.grid button{aspect-ratio:1}body{font-size:14px}}
</style></head><body><main><header>机械臂实验室　 /　 4.1</header>
<h1>两组都学会了先调阈值，再查停机</h1>
<p>同一批 120 个新起点，两组都从 94 次受控放置提高到 109 次，再到 120 次。训练时定向组挽回更多案例，共同验收时两组打平。</p>
<nav id="batch"></nav><nav id="phase"></nav>
<section><h2 id="heading"></h2><div id="why"></div>
<table><thead><tr><th>验证策略</th><th>受控放置</th><th>挽回</th><th>退化</th><th>执行</th><th>回读</th></tr></thead><tbody id="results"></tbody></table>
<small>绿行是选中版本。挽回和退化相对本轮起始版，验收页相对初版。执行含原回合，回读只计重置验证。</small></section>
<div class="cols"><section><h2>逐例查看</h2><div class="wrap legend" id="legend"></div><div class="grid" id="grid"></div>
<div class="wrap" id="jumps"></div></section><section id="info"></section></div>
<footer><p>0 ms 和 38 ms 是同一批任务的两种初诊视角。仿真在原回合结束后重置，按最后一次验证判分。两组在共同验收使用同一版时共享物理结果。</p>
<div class="links"><a href="manifest.json">实验协议</a><a href="versions.json">冻结版本</a><a href="assessment.json">验收决定</a><a href="recount.json">独立复算</a></div></footer>
<script>
const data=__ARCHIVE__,el=id=>document.getElementById(id),buttons=(id,vals,index,fn)=>{
 el(id).replaceChildren(...vals.map((s,i)=>{let b=document.createElement('button');b.textContent=s;b.setAttribute('aria-pressed',i===index);b.onclick=()=>fn(i);return b}))};
const keys=['final','r1-targeted','r1-random','r2-targeted','r2-random'],label=m=>({'base':'初版','all':'4.0.1 全查','base+stop':'初版＋停机','25.0+stop':'25.0＋停机'}[m]||m+' mm'),
actions={none:'原样复跑',dense:'密集回读',fast:'快速纠正'};
let stage=0,view=0,sel=-1;
function render(){
 const k=keys[stage],s=data[k].summary,rows=data[k].rows.filter(x=>x.phase===(view?38:0)),final=!stage,r2=stage>=3;
 const before=r2?'25.0':'base',best=final?'25.0+stop':s.selected,order=final?['base','all','25.0','25.0+stop']:Object.keys(s.stats);
 buttons('batch',['共同验收','第一轮 · 定向','第一轮 · 随机','第二轮 · 定向','第二轮 · 随机'],stage,i=>{stage=i;sel=-1;render()});
 buttons('phase',['写入时 · 0 ms','步末 · 38 ms'],view,i=>{view=i;render()});
 el('heading').textContent=final?'16 种扰动各 5 题，另有 40 题无扰动':('本轮覆盖 '+Object.keys(s.cells).length+' 种扰动，另有 40 题无扰动');
 el('why').innerHTML='<p>'+(final?'两个训练分支选出的版本完全相同。比较第一轮和第二轮时，后者新增 11 次成功。':r2?'第一轮更新后，尚有两类强扰动导致停机。第二轮加入停机取证后，仍有一题无扰动停机。':stage===1?'25.0 和 24.5 mm 的成绩和开销一样，按预设顺序选择 25.0 mm。':'25.0 和 24.5 mm 挽回数相同，25.0 mm 所需验证更少。')+'</p>';
 el('results').innerHTML=order.map(m=>{let v=s.stats[m][view?'38':'0'];return '<tr class="'+(m===best?'best':'')+'"><td>'+label(m)+'</td><td>'+v.controlled+' / '+v.n+'<span class="bar"><i style="width:'+100*v.controlled/v.n+'%"></i></span></td><td>'+v.gained+'</td><td>'+v.lost+'</td><td>'+v.executions+'</td><td>'+v.reads.toLocaleString('en-US')+'</td></tr>'}).join('');
 const mark=x=>!x.metrics[best].controlled?'miss':x.metrics[before].controlled?'steady':(r2||final&&!x.metrics['25.0'].controlled)?'second':'gain';
 const legend={steady:'原已通过',gain:'调阈值挽回',second:'查停机挽回',miss:'仍失败'};
 let types=Object.keys(legend).filter(t=>rows.some(x=>mark(x)===t));
 el('legend').innerHTML=types.map(t=>'<span class="'+t+'">'+legend[t]+' '+rows.filter(x=>mark(x)===t).length+'</span>').join('');
 buttons('jumps',types.filter(t=>t!=='steady').map(t=>'看'+legend[t]),-1,i=>{sel=rows.findIndex(x=>mark(x)===types.filter(t=>t!=='steady')[i]);render()});
 if(sel<0)sel=rows.findIndex(x=>mark(x)===(r2?'miss':final?'second':'gain'));
 buttons('grid',rows.map((x,i)=>i+1),sel,i=>{sel=i;render()});
 [...el('grid').children].forEach((b,i)=>{b.className=mark(rows[i]);b.title=rows[i].seed+' · '+legend[b.className]});
 const r=rows[sel],c=r.cell.match(/t(\d+)v(\d+)/),m=r.metrics[best],stop=r.symptom==='gate_stop';
 el('info').innerHTML='<strong>第 '+(sel+1)+' 题 · '+legend[mark(r)]+'</strong><br>起点 '+r.seed+'　'+(c?'第 66 步 '+c[1]+' ms / +'+(+c[2]/1000).toFixed(3):'无扰动')+
 '<p>原回合执行 '+r.steps+' 步，'+(stop?'门禁停机':('松爪前夹指均值 '+r.mm.toFixed(3)+' mm'))+'。'+(r.finding==='target'?'初诊已见目标冲突。':'初诊未见目标冲突。')+'</p>松爪前窗口的接触指数量<br>'+
 r.contacts.map(n=>'<span class="tick '+(n===2?'':'bad')+'">'+n+'</span>').join('')+'<p>每格 2 ms，严格判分要求连续五格双指接触。</p>'+
 '<table>'+order.map(a=>'<tr><td>'+label(a)+'</td><td>'+r.metrics[a].steps.map(t=>actions[t]).join(' → ')+'</td><td>'+(r.metrics[a].controlled?'通过':'失败')+'</td></tr>').join('')+'</table>'+
 '<p>'+(r.seed===13400126?'第 66 步后疑似滑移。回读未发现目标冲突，保留停机。':m.restored.length?'重置验证中，第 '+m.restored[0][0]+' 步 '+m.restored[0][1]+' ms 纠正了执行器目标。':'选中策略未纠正目标。')+'</p><a href="'+k+'/cases.jsonl">查看逐例数据</a>';
}
render();
</script></main></body></html>"""

if __name__=="__main__":
    build(Path(sys.argv[1]))
