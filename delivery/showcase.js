(function () {
  "use strict";
  var DATA = JSON.parse(document.getElementById("showcase-data").textContent);
  var CELL_BY_SEED = {};
  DATA.matrix.cells.forEach(function (c) { CELL_BY_SEED[c.seed] = c; });
  var SOURCE_SHA = {};
  DATA.sources.forEach(function (s) { SOURCE_SHA[s.path] = s.sha256; });

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (ch) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[ch];
    });
  }

  var dialog = document.getElementById("ev-dialog");
  var dlgTitle = document.getElementById("ev-title");
  var dlgMeta = document.getElementById("ev-meta");
  var dlgBody = document.getElementById("ev-body");

  function openDialog(title, meta, text) {
    dlgTitle.textContent = title;
    dlgMeta.textContent = meta;
    dlgBody.textContent = text;
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }

  function openEvidenceKey(key) {
    var entry = DATA.evidence[key];
    if (!entry) return;
    openDialog(entry.label || key, "来源：" + (entry.path || "") + (entry.sha256 ? "  ·  SHA256 " + entry.sha256 : ""),
      JSON.stringify(entry.data, null, 2));
  }

  function openCaseEvidence(seed) {
    var c = CELL_BY_SEED[seed];
    if (!c) return;
    var rel = "results/phase3-7-grade/cases.jsonl";
    openDialog("起点 " + seed + " 逐例判分与候选配对记录",
      "来源：" + rel + "  ·  SHA256 " + SOURCE_SHA[rel] + "（另含 3.8 训练批配对候选结果）",
      JSON.stringify({
        case_3_7: c.raw,
        paired_candidate_3_8: {
          seed: c.seed, candidate_success: c.cand_success, candidate_steps: c.cand_steps,
          final_error_mm: c.cand_error_mm, extra_steps: c.extra_steps
        },
        independent_followup_3_7: c.followup
      }, null, 2));
  }

  document.getElementById("ev-dialog-close").addEventListener("click", function () {
    if (typeof dialog.close === "function") dialog.close();
    else dialog.removeAttribute("open");
  });
  dialog.addEventListener("click", function (e) {
    if (e.target === dialog) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  });

  function detailHtml(c) {
    var h = '<div class="stage">' + esc(c.task_label) + " · 第 " + c.task_id + " 题第 " + c.instance + " 格</div>";
    h += '<h3>起点 ' + c.seed + (c.success ? '<span class="pill ok">原版通过</span>' : '<span class="pill bad">原版下放被拦</span>') + "</h3>";
    h += "<p>访问顺序 " + esc(c.initial_order) + " → " + esc(c.final_order) + "（要求 " + esc(c.required_order) + "）。两站合规：" +
      (c.checkpoint_compliant ? "是" : "否") + "；搬运全程持物：" + (c.carried_in_air ? "是" : "否") + "。";
    if (c.visit_last) h += "临时要求 <code>" + esc(c.visit_last) + "</code> 后访（" + esc(c.revision_kind) + "）。";
    h += "</p>";
    if (c.success) {
      h += "<p><b>原版执行结果</b>：第 " + c.steps + " 步完成任务，终态误差 " + c.final_error_mm.toFixed(3) +
        " mm；结局 <code>" + esc(c.end_reason) + "</code>。</p>";
    } else {
      h += "<p><b>原版执行结果</b>：第 " + c.steps + " 步在 <code>" + esc(c.stage) + "</code> 阶段触发 <code>" +
        esc(c.gate_reason) + "</code>，相对偏移 <b>" + c.drift_mm.toFixed(3) + " mm</b> 越过 10 mm 警戒线，夹爪开度变化 " +
        (c.aperture_change_mm == null ? "—" : c.aperture_change_mm.toFixed(3)) + " mm（未达 15 mm 判据），门禁拒绝了 <code>" +
        esc(c.rejected_action || "下一动作") + "</code> 动作并停机，终点误差 " + c.final_error_mm.toFixed(3) + " mm。</p>";
    }
    h += "<p><b>axes_2mm 候选（另跑同起点）</b>：第 " + c.cand_steps + " 步完成，终点误差 " + c.cand_error_mm.toFixed(2) +
      " mm（额外控制步 +" + c.extra_steps + "）。</p>";
    if (c.success) {
      h += '<p class="sub">这条成功实例同时用于反事实对照，检查候选是否把原本能完成的题改坏（退化检查）。</p>';
    } else {
      h += "<p><b>独立续跑证据</b>：另开仿真精确重放到停机点后继续原放置技能，持续双指夹持，最终完成放置、误差 <b>" +
        c.followup.final_error_mm.toFixed(3) + " mm</b>。这支持“误拦”解释，但属于反事实随访，<b>不补记正式成绩</b>，该实例正式结果仍是失败。</p>";
    }
    h += '<div class="btn-row"><button type="button" class="btn small ev-open" data-case-seed="' + c.seed + '">查看该例完整判分 JSON</button></div>';
    return h;
  }

  function selectSeed(seed) {
    var c = CELL_BY_SEED[seed];
    if (!c) return false;
    document.querySelectorAll("#matrix button.cell").forEach(function (btn) {
      var on = Number(btn.getAttribute("data-seed")) === Number(seed);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.classList.toggle("selected", on);
    });
    document.getElementById("case-detail").innerHTML = detailHtml(c);
    return true;
  }

  document.getElementById("matrix").addEventListener("click", function (e) {
    var btn = e.target.closest("button.cell");
    if (btn) selectSeed(Number(btn.getAttribute("data-seed")));
  });
  document.querySelectorAll("[data-focus-seed]").forEach(function (btn) {
    btn.addEventListener("click", function () { selectSeed(Number(btn.getAttribute("data-focus-seed"))); });
  });
  document.addEventListener("click", function (e) {
    var evBtn = e.target.closest(".ev-btn");
    if (evBtn) openEvidenceKey(evBtn.getAttribute("data-ev"));
    var caseBtn = e.target.closest("[data-case-seed]");
    if (caseBtn) openCaseEvidence(Number(caseBtn.getAttribute("data-case-seed")));
  });

  document.querySelectorAll("[data-player-step]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = btn.getAttribute("data-player-step");
      var iframe = document.getElementById("pair-player");
      try {
        var doc = iframe.contentDocument;
        if (!doc) return;
        var slider = doc.getElementById("slider");
        if (slider) {
          slider.value = target;
          slider.dispatchEvent(new Event("input", {bubbles: true}));
          slider.dispatchEvent(new Event("change", {bubbles: true}));
        }
      } catch (err) {
        iframe.setAttribute("data-step-jump-note", String(err));
      }
    });
  });

  if ("IntersectionObserver" in window) {
    var links = Array.prototype.slice.call(document.querySelectorAll("nav.tour a"));
    var map = {};
    links.forEach(function (a) { map[a.getAttribute("href").slice(1)] = a; });
    var obs = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          links.forEach(function (a) { a.classList.remove("active"); });
          if (map[en.target.id]) map[en.target.id].classList.add("active");
        }
      });
    }, {rootMargin: "-15% 0px -70% 0px"});
    ["tour-1", "tour-2", "tour-3", "tour-4", "tour-5", "evidence"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) obs.observe(el);
    });
  }

  window.__showcase = {selectSeed: selectSeed, openEvidenceKey: openEvidenceKey};
})();
