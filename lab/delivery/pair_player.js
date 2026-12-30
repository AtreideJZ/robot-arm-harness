(() => {
"use strict";
const $ = id => document.getElementById(id);
const data = JSON.parse($("pairPayload").textContent);
const {cases, frames, provenance, thresholds} = data;
const stageNames = {reset:"复位", approach:"对准", descend:"下降", grasp:"合爪", lift:"试提",
    carry:"搬运", lower:"下放", release:"松开", retract:"撤手", hold:"持稳"};
const reasonNames = {following:"持续跟随", possible_slip:"疑似滑移", lift_followed:"试提持稳确认",
    planned_release:"计划松开", release_expected:"松开阶段", block_stayed_down:"方块未抬起",
    early_aperture:"开度提前变化", vertical_drift:"竖直漂移超阈", horizontal_drift:"水平偏移超阈",
    needs_new_lift:"需重新确认持物", aperture_changed:"夹爪开口变化"};
const fmt = (x, n=2) => Number(x).toFixed(n);
const mm = (m, n=2) => m == null ? "—" : fmt(m*1000, n) + " mm";
const signedMm = (m, n=2) => {
    if (m == null) return "—";
    const v = Math.abs(m*1000) < 0.005 ? 0 : m*1000;
    return (v >= 0 ? "+" : "") + fmt(v, n) + " mm";
};
const th = {current: thresholds.current, candidate: thresholds.candidate};

let currentCase = null, lanes = [], marks = [], last = 0, step = 0, running = false, timer = null, due = 0;
const imageCache = new Map();

function cachedImage(id) {
    if (!imageCache.has(id)) {
        const img = new Image();
        img.src = "data:image/webp;base64," + frames[id];
        imageCache.set(id, img);
    }
    return imageCache.get(id);
}

function laneState(lane, globalStep) {
    const n = Math.max(0, Math.min(globalStep, lane.end));
    return {observationStep: n, frameId: lane.arm.rows[n].frame, frozen: globalStep > lane.end};
}

function buildLane(side) {
    const arm = currentCase[side];
    const root = document.createElement("article");
    root.className = "card";
    root.dataset.side = side;
    const head = document.createElement("div");
    head.className = "card-head";
    const h2 = document.createElement("h2");
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = side === "current" ? "原" : "候";
    const htitle = document.createElement("span");
    htitle.textContent = arm.label;
    h2.append(tag, htitle);
    const rawBtn = document.createElement("button");
    rawBtn.type = "button";
    rawBtn.className = "raw-btn";
    rawBtn.textContent = "原始证据";
    head.append(h2, rawBtn);

    const scene = document.createElement("div");
    scene.className = "scene";
    const img = document.createElement("img");
    img.alt = arm.label + "仿真画面";
    const obsBadge = document.createElement("span");
    obsBadge.className = "obs-badge";
    const stateBadge = document.createElement("span");
    stateBadge.className = "state-badge";
    scene.append(img, obsBadge, stateBadge);

    const stats = document.createElement("div");
    stats.className = "stats";
    const cells = [];
    for (const label of ["距目标误差", "接触（指/桌）", "方块高度"]) {
        const span = document.createElement("span");
        span.textContent = label;
        const b = document.createElement("b");
        span.append(b);
        stats.append(span);
        cells.push(b);
    }

    const readout = document.createElement("div");
    readout.className = "readout";
    const monLine = document.createElement("div");
    monLine.className = "line";
    const monSmall = document.createElement("small");
    monSmall.textContent = "监测";
    const monVal = document.createElement("strong");
    monLine.append(monSmall, monVal);
    const gateLine = document.createElement("div");
    gateLine.className = "line";
    const gateSmall = document.createElement("small");
    gateSmall.textContent = "门禁/动作";
    const gateVal = document.createElement("strong");
    gateVal.className = "decision-text";
    gateLine.append(gateSmall, gateVal);
    const deltaBox = document.createElement("div");
    deltaBox.className = "deltas-mini";
    readout.append(monLine, gateLine, deltaBox);

    const meta = document.createElement("div");
    meta.className = "meta";
    const metaLeft = document.createElement("span");
    const metaRight = document.createElement("span");
    metaRight.textContent = `执行动作 ${arm.executed_actions} 条 · 最后观测第 ${arm.end_step} 步`;
    meta.append(metaLeft, metaRight);

    root.append(head, scene, stats, readout, meta);
    $("lanes").append(root);
    const lane = {side, arm, end: arm.end_step, root, img, obsBadge, stateBadge, cells,
                  monVal, gateVal, deltaBox, metaLeft, rawBtn};
    rawBtn.onclick = () => showEvidence(lane);
    return lane;
}

function gateLineText(lane, n, st) {
    const {arm, end} = lane;
    const check = arm.checks[n];
    const stageLabel = s => stageNames[s] || s || "";
    if (n < end) {
        const next = check.executed_step != null ? check.executed_step : n + 1;
        const stage = check.executed_stage || (arm.actions[n] && arm.actions[n].stage);
        const base = `在第 ${n} 步观测后放行并执行第 ${next} 步动作（${stageLabel(stage)}）。`;
        return st.frozen ? `末帧冻结：本侧已在第 ${n} 步观测后结束；` + base : base;
    }
    if (arm.stop && arm.result.end_reason === "gate_blocked") {
        const r = arm.stop.rejected_step;
        const base = `在第 ${n} 步观测后拒绝第 ${r} 步动作（${stageLabel(arm.stop.blocked_stage)}，原因 ${arm.stop.monitor_reason}）。`;
        const tail = st.frozen
            ? `任务已结束，没有第 ${r} 步及之后的动作；画面冻结在第 ${n} 步观测（拦的是第 ${r} 步动作，不是第 ${n} 步）。`
            : `第 ${n} 步动作已执行完毕，第 ${r} 步动作被拦下；继续右移进度可见右侧候选执行第 ${r} 步。`;
        return (st.frozen ? "末帧冻结：" : "") + base + tail;
    }
    const err = mm(arm.result.final_error_m);
    const base = `在第 ${n} 步观测后计划结束（${arm.result.end_reason}，${arm.result.success ? "环境判分通过" : "环境判分未通过"}，终点误差 ${err}）。`;
    return st.frozen ? `末帧冻结（本侧已结束）：` + base : base;
}

function updateLane(lane) {
    const nState = laneState(lane, step);
    const {observationStep:n, frameId, frozen} = nState;
    const {arm} = lane, row = arm.rows[n], check = arm.checks[n], m = check.monitor;
    if (lane.img.dataset.frame !== String(frameId)) {
        lane.img.src = cachedImage(frameId).src;
        lane.img.dataset.frame = String(frameId);
    }
    for (const id of lane.arm.rows.slice(Math.max(0, n - 1), Math.min(lane.end, n + 4) + 1).map(r => r.frame)) {
        cachedImage(id);
    }
    lane.obsBadge.textContent = frozen ? `末帧冻结 · 第 ${n} 步观测` : `第 ${n} 步观测`;
    const badge = (text, cls) => {lane.stateBadge.textContent = text; lane.stateBadge.className = "state-badge" + (cls ? " " + cls : "");};
    if (frozen) {
        badge("提前停止 · 末帧冻结", "freeze");
    } else if (arm.stop && n === lane.end) {
        badge("门禁拦截停机", "halt");
    } else if (n === lane.end && arm.result.success) {
        badge("任务完成");
    } else if (row.candidate_warning) {
        badge("候选分量告警：" + (reasonNames[row.candidate_warning] || row.candidate_warning), "warn");
    } else {
        badge("进行中");
    }
    lane.cells[0].textContent = mm(row.error_m);
    lane.cells[1].textContent = `${["0", "单", "双"][row.fingers] || row.fingers} 指 · ${row.table ? "触桌" : "离桌"}`;
    lane.cells[2].textContent = fmt(row.block[2]*100, 2) + " cm";
    lane.monVal.textContent = `${reasonNames[m.reason] || m.reason}（${m.verdict} / ${m.reason}）`;
    lane.gateVal.textContent = gateLineText(lane, n, nState);
    lane.gateVal.classList.toggle("warn", !!(arm.stop && n === lane.end));
    const d = row.deltas;
    lane.deltaBox.textContent = d
        ? `分量 xy ${mm(d.xy)} · z ${signedMm(d.z)} · opening ${signedMm(d.opening)}`
        : "分量 xy / z / opening：第 21 步试提锚点前不适用";
    lane.metaLeft.textContent = `${n} 步观测 · ${stageNames[row.stage] || row.stage} · ${fmt(n*currentCase.dt, 2)} s`;
}

function candidateHit(d, kind) {
    if (!d) return null;
    if (kind === "xy") return d.xy >= th.candidate.xy_m;
    if (kind === "z") return Math.abs(d.z) >= th.candidate.z_m;
    return Math.abs(d.opening) >= th.candidate.opening_m;
}

function renderCompTable() {
    const body = $("compBody");
    body.replaceChildren();
    if (!lanes.length) return;
    const curRow = currentCase.current.rows[laneState(lanes[0], step).observationStep];
    const candRow = currentCase.candidate.rows[laneState(lanes[1], step).observationStep];
    const dc = curRow.deltas, dk = candRow.deltas;
    const rows = [
        {key:"xy", label:"xy 水平偏移", get:d => d ? mm(d.xy) : "—", thText:`候选 xy ≥ ${mm(th.candidate.xy_m)}`,
         judge: dc && dk ? `候选规则：${candidateHit(dc,"xy") ? "达到阈值" : "未达阈值"}${curRow.candidate_warning === "horizontal_drift" ? "（触发 horizontal_drift）" : ""}` : "—", over: dc ? candidateHit(dc,"xy") : false},
        {key:"z", label:"z 竖直偏移", get:d => d ? signedMm(d.z) : "—", thText:`候选 |z| ≥ ${mm(th.candidate.z_m)}`,
         judge: dc && dk ? `候选规则：${candidateHit(dc,"z") ? "达到阈值" : "未达阈值"}${curRow.candidate_warning === "vertical_drift" ? "（触发 vertical_drift）" : ""}` : "—", over: dc ? candidateHit(dc,"z") : false},
        {key:"opening", label:"opening 开度变化", get:d => d ? signedMm(d.opening) : "—", thText:`候选 |opening| ≥ ${mm(th.candidate.opening_m)}（原版 ${mm(th.current.aperture_change_m)}）`,
         judge: dc && dk ? `候选规则：${candidateHit(dc,"opening") ? "达到阈值" : "未达阈值"}` : "—", over: dc ? candidateHit(dc,"opening") : false},
        {key:"total", label:"total 三维总偏移（drift）", get:d => d ? mm(d.total) : "—", thText:`原版 drift ≥ ${mm(th.current.drift_warning_m)} 触发 possible_slip 告警`,
         judge: dc ? `原版监测：${lanes[0].arm.checks[laneState(lanes[0], step).observationStep].monitor.reason} · 候选覆盖判定：${candRow.reason}` : "第 21 步锚点前", over: dc ? dc.total >= th.current.drift_warning_m : false},
    ];
    for (const r of rows) {
        const tr = document.createElement("tr");
        for (const [text, cls] of [[r.label, ""], [r.get(dc), "num"], [r.get(dk), "num"], [r.thText, ""]]) {
            const td = document.createElement("td");
            td.textContent = text;
            if (cls) td.className = cls;
            tr.append(td);
        }
        const td = document.createElement("td");
        td.textContent = r.judge;
        if (r.over) td.className = "exceed";
        tr.append(td);
        body.append(tr);
    }
}

function explain() {
    const box = $("forkBanner");
    if (!currentCase.diverges) {
        box.className = "fork-banner shared";
        box.textContent = `${currentCase.title}：两臂轨迹与动作完全一致（共 ${currentCase.shared_observation_count} 个观测、${currentCase.shared_action_count} 条实发动作），均在第 ${currentCase.horizon} 步完成，无分叉。${currentCase.shared_prefix_label}`;
        return;
    }
    const fork = currentCase.fork_observation_step, rej = currentCase.rejected_action_step;
    if (step < fork) {
        box.className = "fork-banner shared";
        box.textContent = `共享前缀阶段：${currentCase.shared_prefix_label}。当前在第 ${step} 步观测，第 ${fork} 步观测后才会出现门禁决定分叉。`;
    } else if (step === fork) {
        box.className = "fork-banner";
        box.textContent = `决定分叉点（${currentCase.fork_detail.summary}）注意：第 ${fork} 步动作本身两侧均已执行且物理观测相同；被拦的是第 ${rej} 步动作。`;
    } else {
        const c = currentCase.current, k = currentCase.candidate;
        box.className = "fork-banner";
        box.textContent = `分叉后：左侧原版已在第 ${fork} 步观测后拒绝第 ${rej} 步动作并停机，画面冻结在第 ${fork} 步观测（当前同步位置第 ${step} 步观测）；右侧候选继续执行，当前已到达第 ${Math.min(step, k.end_step)} 步观测${step >= k.end_step ? "（候选已于第 " + k.end_step + " 步完成，终点误差 " + mm(k.result.final_error_m) + "）" : "，继续朝第 " + k.end_step + " 步推进"}。`;
    }
}

function paint() {
    for (const lane of lanes) updateLane(lane);
    $("posNum").textContent = step;
    $("posMax").textContent = `/ ${last} 观测步`;
    $("posTime").textContent = fmt(step * currentCase.dt, 2) + " s";
    $("slider").value = step;
    $("slider").setAttribute("aria-valuetext", `第 ${step} 步观测，共 ${last} 步观测`);
    $("prevBtn").disabled = step === 0;
    $("nextBtn").disabled = step === last;
    $("railMarks").querySelectorAll("i").forEach((el, i) => el.classList.toggle("past", marks[i][0] <= step));
    [...$("keySteps").querySelectorAll("button")].forEach((btn, i) => btn.setAttribute("aria-current", String(marks[i][0] === step)));
    explain();
    renderCompTable();
    const label = running ? "暂停" : (step === last ? "重播" : "播放");
    $("playBtn").textContent = label;
    $("playBtn").setAttribute("aria-label", label);
}

function stop() {
    if (timer) clearTimeout(timer);
    timer = null;
    running = false;
}

function seek(n) {
    stop();
    step = Math.max(0, Math.min(last, Math.round(Number(n) || 0)));
    paint();
}

function schedule() {
    due += 1000 * currentCase.dt / Number($("speed").value);
    timer = setTimeout(() => {
        if (!running) return;
        step += 1;
        paint();
        const atKey = $("pauseKey").checked && marks.some(([n]) => n === step);
        if (step >= last || atKey) {
            stop();
            paint();
        } else {
            schedule();
        }
    }, Math.max(0, due - performance.now()));
}

function togglePlay() {
    if (running) {
        stop();
        paint();
        return;
    }
    if (step >= last) step = 0;
    running = true;
    due = performance.now();
    paint();
    schedule();
}

function makeMarks() {
    const map = new Map();
    const add = (n, label) => {
        if (n != null && n >= 0 && n <= last && !map.has(n)) map.set(n, label);
    };
    add(0, "复位观测");
    add(21, "试提锚点");
    if (last >= 61) add(61, "下放观测");
    if (currentCase.diverges && currentCase.fork_observation_step != null) {
        const f = currentCase.fork_observation_step, r = currentCase.rejected_action_step;
        add(f, `第${f}步后拒${r}`);
        add(f + 1, `分叉后第${f + 1}步`);
    }
    add(currentCase.current.end_step, currentCase.current.result.success ? "原版完成" : "原版停机");
    add(currentCase.candidate.end_step, currentCase.candidate.result.success ? "候选完成" : "候选停机");
    return [...map.entries()].sort((a, b) => a[0] - b[0]);
}

function selectCase(seed, atStep) {
    const found = cases.find(c => c.seed === Number(seed)) || cases[0];
    stop();
    currentCase = found;
    last = found.horizon;
    [...$("caseTabs").children].forEach(btn => btn.setAttribute("aria-selected", String(Number(btn.dataset.seed) === found.seed)));
    $("caseSummary").textContent = `Seed ${found.seed} · ${found.layout.key} · ${found.title} · 单例展示`;
    $("forkBanner").textContent = found.shared_prefix_label;
    $("lanes").replaceChildren();
    lanes = [buildLane("current"), buildLane("candidate")];

    marks = makeMarks();
    $("keySteps").replaceChildren();
    const lbl = document.createElement("span");
    lbl.className = "lbl";
    lbl.textContent = "关键步：";
    $("keySteps").append(lbl);
    $("railMarks").replaceChildren();
    for (const [n, label] of marks) {
        const dot = document.createElement("i");
        dot.style.left = (last ? n / last * 100 : 0) + "%";
        dot.title = label;
        $("railMarks").append(dot);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = `${n} ${label}`;
        btn.onclick = () => seek(n);
        $("keySteps").append(btn);
    }
    $("slider").max = last;
    $("trackNote").textContent = `步号口径：进度条数值 n 为观测步号（第 0 步为复位，第 n≥1 步观测由第 n 步动作产生）。${found.shared_prefix_label}。提前结束侧在 n 超过其最后观测步后冻结在末帧，另一侧继续。`;
    const start = atStep != null ? atStep : (found.fork_observation_step != null ? found.fork_observation_step : Math.min(64, last));
    seek(start);
}

function addBlock(title, path, value) {
    const h = document.createElement("h4"), small = document.createElement("small"), pre = document.createElement("pre");
    h.textContent = title;
    small.textContent = path;
    pre.textContent = JSON.stringify(value, null, 2);
    $("dlgBody").append(h, small, pre);
}

function openDialog(title, note) {
    stop();
    $("dlgTitle").textContent = title;
    $("dlgBody").replaceChildren();
    const p = document.createElement("p");
    p.textContent = note;
    $("dlgBody").append(p);
    const modal = $("evidenceModal");
    if (typeof modal.showModal === "function" && !modal.open) modal.showModal();
    else modal.setAttribute("open", "");
    paint();
}

function closeDialog() {
    const modal = $("evidenceModal");
    if (typeof modal.close === "function" && modal.open) modal.close();
    else modal.removeAttribute("open");
}

function sourceText(arm) {
    const rawPath = provenance.source_files.raw || "results/phase3-9-final-runs/raw.jsonl.gz";
    if (provenance.mode === "archive") {
        return `来源：存档回放 · ${rawPath} 解压后第 ${arm.source_ref.raw_line} 行 · runs.${arm.side}；正式判分见 cases.jsonl 第 ${arm.source_ref.grade_line} 行。`;
    }
    return `来源：现场重跑 · evolution_monitor.execute_layout(layout, ${arm.side === "current" ? "None" : "candidate_config"}) 本次实际返回记录；完整可审计记录另存于 runs.json。`;
}

function showEvidence(lane) {
    const nState = laneState(lane, step);
    const n = nState.observationStep, arm = lane.arm;
    const note = sourceText(arm) + (nState.frozen
        ? ` 当前同步位置为第 ${step} 步观测，但本侧在第 ${n} 步观测后已停机，以下展示第 ${n} 步末步观测证据，本侧不存在第 ${n + 1} 步及之后的任务动作。`
        : " 数组下标从 0 开始：trace[n] 与 checks[n] 是第 n 步观测，actions[n] 是产生下一观测的第 n+1 步动作。");
    openDialog(`${arm.label} · 第 ${n} 步观测原始证据`, note);
    addBlock("监测、门禁与调度执行记录", `${arm.side}.checks[${n}]`, arm.checks[n]);
    const decisions = arm.decisions.map((d, i) => ({d, i})).filter(x => x.d.env_step === n);
    for (const {d, i} of decisions) addBlock("本步调度决策", `${arm.side}.decisions[${i}]`, d);
    if (n > 0) addBlock("产生本观测的实发动作", `${arm.side}.actions[${n - 1}]`, arm.actions[n - 1]);
    if (n < lane.end) addBlock("下一条已执行动作", `${arm.side}.actions[${n}]`, arm.actions[n]);
    addBlock("本步完整物理观测与轨迹记录", `${arm.side}.trace[${n}]`, arm.trace[n]);
    addBlock("独立环境判分与路线评分", `${arm.side}.result`, arm.result);
    addBlock("run_metrics 核验摘要", `${arm.side}.metrics`, arm.metrics);
}

function showProvenance() {
    openDialog(`来源与完整性核验 · ${provenance.source_label}`,
               provenance.sample_note + " " + provenance.control_note);
    addBlock("provenance（含输入 SHA-256 与模式）", "payload.provenance", provenance);
    addBlock("本例冻结 layout 与正式判分摘要", "case.grade / case.layout", {layout: currentCase.layout, grade: currentCase.grade});
}

$("caseTabs").replaceChildren(...cases.map(c => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.seed = c.seed;
    btn.setAttribute("role", "tab");
    btn.textContent = `${c.title} · ${c.seed}`;
    btn.onclick = () => selectCase(c.seed);
    return btn;
}));

const isLive = provenance.mode === "live";
$("modeBadge").textContent = provenance.source_label;
$("modeBadge").classList.toggle("live", isLive);
$("modeBanner").classList.toggle("live", isLive);
$("modeBanner").textContent = isLive
    ? `现场重跑：本次调用 execute_layout 真实运行原版与候选并用 physical / run_metrics 独立核验，核心 result/trace/actions/checks/decisions 与冻结存档一致（wall_seconds 与规划 request_id、elapsed_ms 每次可变）。${provenance.sample_note} ${provenance.control_note}`
    : `存档回放：轨迹与判分来自冻结存档（${provenance.source_files.raw}），非本次新跑任务；全部画面由 MuJoCo 按实发动作重新物理重放渲染并逐观测核对。${provenance.sample_note} ${provenance.control_note}`;
$("thresholdsInfo").textContent = `原版监测阈值：三维总偏移 drift 告警 ≥ ${mm(th.current.drift_warning_m)}（另有开度变化阈值 ${mm(th.current.aperture_change_m)}）。候选 ${provenance.candidate_name} 分量阈值：xy ≥ ${mm(th.candidate.xy_m)}、|z| ≥ ${mm(th.candidate.z_m)}、|opening| ≥ ${mm(th.candidate.opening_m)}；候选只在基础结论为 following / possible_slip / needs_new_lift 时替换告警原因，强失去夹持与释放对齐保护保持不变。`;
$("footNote").textContent = `${provenance.renderer} · 25 维观测容差 1e-8 · ${provenance.control_note} 可独立双击打开，也可嵌入主页面。`;

$("startBtn").onclick = () => seek(0);
$("prevBtn").onclick = () => seek(step - 1);
$("nextBtn").onclick = () => seek(step + 1);
$("playBtn").onclick = togglePlay;
$("slider").oninput = e => seek(Number(e.target.value));
$("speed").onchange = () => {if (running) {stop(); togglePlay();}};
$("provBtn").onclick = showProvenance;
$("helpBtn").onclick = () => {
    openDialog("同步回放与步号口径说明", provenance.step_convention);
    const div = document.createElement("div");
    div.textContent = "快捷键：空格 播放/暂停；← / → 上一步 / 下一步；Home 回第 0 步；End 到最后观测步。每步 40 ms。左栏为原版监测（现行默认），右栏为候选 axes_2mm。主案例在第 64 步观测后原版拒绝第 65 步动作并停机，第 65 步起左栏画面冻结在第 64 步观测，右栏继续执行到第 75 步观测完成。点击各栏“原始证据”可核对当步 monitor、gate、actions、trace 与 result 原文。";
    $("dlgBody").append(div);
};
$("dlgClose").onclick = closeDialog;
document.onkeydown = e => {
    if ($("evidenceModal").open || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.target && e.target.matches && e.target.matches("input, select, textarea")) return;
    if (e.key === "ArrowLeft") seek(step - 1);
    else if (e.key === "ArrowRight") seek(step + 1);
    else if (e.key === "Home") seek(0);
    else if (e.key === "End") seek(last);
    else if (e.code === "Space" && !e.repeat) {if (e.target && e.target.tagName === "BUTTON") return; togglePlay();}
    else return;
    e.preventDefault();
};
document.addEventListener("visibilitychange", () => {if (document.hidden && running) {stop(); paint();}});

window.PairPlayer = {
    payload: data,
    selectCase: (seed, at) => selectCase(seed, at),
    seek,
    play: togglePlay,
    pause: () => {stop(); paint();},
    getState: () => ({
        caseSeed: currentCase && currentCase.seed, step, last, running, mode: provenance.mode,
        lanes: lanes.map(l => {
            const s = laneState(l, step);
            return {side: l.side, observationStep: s.observationStep, frameId: s.frameId,
                    frozen: s.frozen, end: l.end, badge: l.stateBadge.textContent};
        }),
    }),
};

const [, hashSeed, hashStep] = (location.hash || "").match(/^#(\d+)(?:\/(\d+))?$/) || [];
const initial = cases.find(c => c.seed === Number(hashSeed)) || cases[0];
selectCase(initial.seed, hashStep != null ? Number(hashStep) : undefined);
})();
