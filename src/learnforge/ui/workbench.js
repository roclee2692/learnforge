/* LearnForge v2.0 本地工作台：零外部依赖、安全 DOM 构造、SSE 热更新。 */
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var state = {
    packs: [], pack: null, view: "dashboard", window: 5,
    page: 1, pageSize: 8, questions: [], questionPages: 1,
    draft: {}, dashboard: null, sandboxCases: null, tierEtag: null,
    tierConcepts: [], tierEditing: false, sse: null, refreshTimer: null, filterTimer: null, toastTimer: null,
    submitting: false, pendingKey: null, pendingSig: null, helpReturnFocus: null,
    lastInput: null, llm: null
  };

  var TYPE_LABELS = {
    choice: "选择", judge: "判断", fill: "填空", calc: "计算/填空",
    sql: "SQL", short: "简答", essay: "论述", sandbox: "沙箱"
  };

  function make(tag, attrs) {
    var node = document.createElement(tag);
    var a = attrs || {};
    Object.keys(a).forEach(function (k) {
      var v = a[k];
      if (v === undefined || v === null) return;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "dataset") Object.assign(node.dataset, v);
      else if (k.slice(0, 2) === "on" && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else node.setAttribute(k, String(v));
    });
    for (var i = 2; i < arguments.length; i++) append(node, arguments[i]);
    return node;
  }

  function append(node, child) {
    if (child === undefined || child === null) return;
    if (Array.isArray(child)) { child.forEach(function (c) { append(node, c); }); return; }
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }

  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }
  function setText(node, text) { clear(node); append(node, String(text == null ? "" : text)); }
  function pct(v) { return v === null || v === undefined ? "—" : Math.round(v * 100) + "%"; }
  function num(v, digits) { return v === null || v === undefined ? "—" : Number(v).toFixed(digits == null ? 2 : digits); }

  function toast(msg, bad) {
    var t = $("#toast");
    if (!t) return;
    t.textContent = String(msg);
    t.hidden = false;
    t.classList.toggle("is-bad", !!bad);
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { t.hidden = true; }, 3200);
  }

  async function api(path, options) {
    var opts = Object.assign({}, options || {});
    opts.headers = Object.assign({ "Accept": "application/json" }, opts.headers || {});
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
      opts.headers["Content-Type"] = "application/json";
    }
    var res = await fetch(path, opts);
    var ct = res.headers.get("content-type") || "";
    var body = ct.indexOf("application/json") >= 0 ? await res.json() : await res.text();
    if (!res.ok) {
      var err = new Error((body && body.error) || ("HTTP " + res.status));
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  function uuid() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
    return "lf-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  // ------------------------------------------------------------ 主题 / 标签页

  function applyTheme(theme, persist) {
    document.documentElement.dataset.theme = theme;
    if (persist) {
      try { localStorage.setItem("lf.theme", theme); } catch (e) { /* 忽略隐私模式 */ }
    }
    var btn = $("#theme-toggle");
    if (btn) btn.textContent = theme === "dark" ? "浅色" : "深色";
  }

  function initTheme() {
    var saved = null;
    try { saved = localStorage.getItem("lf.theme"); } catch (e) { saved = null; }
    var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    var theme = saved || (mq && mq.matches ? "dark" : "light");
    applyTheme(theme, false);
    if (mq && typeof mq.addEventListener === "function") {
      mq.addEventListener("change", function (ev) {
        var manual = null;
        try { manual = localStorage.getItem("lf.theme"); } catch (e) { manual = null; }
        if (!manual) applyTheme(ev.matches ? "dark" : "light", false);
      });
    }
  }

  function switchView(name) {
    state.view = name;
    $$(".tab").forEach(function (t) { t.classList.toggle("is-active", t.dataset.view === name); });
    $$(".view").forEach(function (v) { v.classList.toggle("is-active", v.id === "view-" + name); });
    if (name === "dashboard") loadDashboard();
    if (name === "practice") { loadQuestions(); loadChunks(); }
    if (name === "audit") loadAudit();
  }

  // ------------------------------------------------------------ SSE

  function connectSSE() {
    if (state.sse) { try { state.sse.close(); } catch (e) { /* noop */ } }
    var badge = $("#sse-badge");
    var es = new EventSource("/api/events");
    es.onopen = function () {
      badge.textContent = "SSE 已连接";
      badge.className = "badge badge-ok";
    };
    es.onerror = function () {
      badge.textContent = "SSE 重连中";
      badge.className = "badge badge-wait";
    };
    ["attempt", "error_log", "session", "chunk_review", "chunks", "experience", "bank",
      "write", "tier", "export", "resync"].forEach(function (name) {
      es.addEventListener(name, function () { scheduleRefresh(); });
    });
    es.onmessage = function () { scheduleRefresh(); };
    state.sse = es;
  }

  function scheduleRefresh() {
    if (state.refreshTimer) clearTimeout(state.refreshTimer);
    state.refreshTimer = setTimeout(function () {
      if (state.view === "dashboard") loadDashboard(true);
      if (state.view === "practice") { loadChunks(); }
      if (state.view === "audit" && !state.tierEditing) loadAudit();
    }, 260);
  }

  // ------------------------------------------------------------ 学科

  async function loadPacks() {
    var ov = await api("/api/overview");
    state.packs = ov.packs || [];
    var sel = $("#pack-select");
    clear(sel);
    if (!state.packs.length) {
      append(sel, make("option", { value: "", text: "无学科包" }));
      setText($("#briefing-text"), "尚无学科包：先运行 lf init-data 或 lf init。");
      return;
    }
    state.packs.forEach(function (p) {
      append(sel, make("option", { value: p.pack, text: p.name + " (" + p.pack + ")" }));
    });
    var saved = null;
    try { saved = localStorage.getItem("lf.pack"); } catch (e) { saved = null; }
    state.pack = saved && state.packs.some(function (p) { return p.pack === saved; }) ? saved : state.packs[0].pack;
    state.draft = loadDraft();
    sel.value = state.pack;
    updateOverviewLine(ov);
    await Promise.all([loadDashboard(), loadQuestions(), loadChunks(), loadAudit()]);
  }

  function updateOverviewLine(ov) {
    var node = $("#overview-attempts");
    if (node) node.textContent = "作答 " + (ov.attempts || 0) + " · 盲测 " + (ov.holdout_runs || 0) + " 次";
    var ai = $("#ai-badge");
    if (ai && ov.llm) {
      state.llm = ov.llm;
      if (ov.llm.configured) {
        ai.textContent = "AI 已连接";
        ai.className = "badge badge-ok";
        ai.title = "已检测到环境变量 " + ov.llm.env + "（" + (ov.llm.model || "默认模型") + "）";
      } else {
        ai.textContent = "AI 复制/导入模式";
        ai.className = "badge";
        ai.title = "未配置 " + ov.llm.env + "：客观题本地验算，主观题可一键复制给免费 AI 并粘贴导入批改结果";
      }
    }
  }

  function onPackChange() {
    state.pack = $("#pack-select").value;
    state.page = 1;
    state.pendingKey = null;
    state.pendingSig = null;
    state.draft = loadDraft();
    if ($("#question-concept")) $("#question-concept").value = "";
    if ($("#question-type")) $("#question-type").value = "";
    if ($("#question-search")) $("#question-search").value = "";
    clear($("#blueprint-output"));
    clear($("#session-output"));
    try { localStorage.setItem("lf.pack", state.pack); } catch (e) { /* noop */ }
    loadDashboard();
    loadQuestions();
    loadChunks();
    loadAudit();
  }

  // ------------------------------------------------------------ 看板

  async function loadDashboard(force) {
    if (!state.pack) return;
    var pack = state.pack;
    var fresh = force ? "&fresh=1" : "";
    try {
      var results = await Promise.all([
        api("/api/briefing?pack=" + encodeURIComponent(pack) + fresh),
        api("/api/packs/" + encodeURIComponent(pack) + "/diagnostics?window=" + state.window + fresh),
        api("/api/overview" + (force ? "?fresh=1" : ""))
      ]);
      if (pack !== state.pack) return;
      var briefing = results[0], diag = results[1], ov = results[2];
      state.dashboard = { briefing: briefing, diagnostics: diag, overview: ov };
      setText($("#briefing-text"), briefing.text || "");
      updateOverviewLine(ov);
      renderDashboard(diag, ov);
    } catch (e) {
      setText($("#briefing-text"), "看板加载失败：" + e.message);
    }
  }

  function renderDashboard(diag, ov) {
    var traj = (diag && diag.data && diag.data.trajectory) || null;
    if (!traj) return;
    var bias = traj.topic_mix_bias || {};
    var banner = $("#simpson-banner");
    if (bias.direction === "fake_rise" || bias.direction === "fake_drop") {
      banner.hidden = false;
      banner.className = "banner" + (bias.direction === "fake_drop" ? " banner-danger" : "");
      banner.textContent = (bias.direction === "fake_rise" ? "辛普森提示 · 虚高：" : "辛普森提示 · 表面下滑：") +
        (bias.explanation || "");
    } else {
      banner.hidden = true;
    }
    drawTrend(traj);
    renderConvergence(traj.error_convergence || {});
    renderRubric(diag.data.rubric || {});
    renderCalibration(traj.calibration_alert || {});
  }

  function svg(tag, attrs) {
    var node = document.createElementNS(NS, tag);
    var a = attrs || {};
    Object.keys(a).forEach(function (k) { if (a[k] !== undefined && a[k] !== null) node.setAttribute(k, String(a[k])); });
    for (var i = 2; i < arguments.length; i++) {
      if (arguments[i] !== undefined && arguments[i] !== null) node.appendChild(arguments[i]);
    }
    return node;
  }

  function drawTrend(traj) {
    var box = $("#trend-chart");
    if (!box) return;
    clear(box);
    var days = traj.days || [];
    if (!days.length) {
      append(box, make("p", { class: "muted", text: "暂无作答数据。" }));
      return;
    }
    var W = 760, H = 250, L = 40, R = 12, T = 14, B = 28;
    var iw = W - L - R, ih = H - T - B;
    var x = function (i) { return L + (days.length === 1 ? iw / 2 : i * iw / (days.length - 1)); };
    var y = function (v) { return T + (1 - Math.max(0, Math.min(1, v))) * ih; };
    var g = svg("g");
    [0, 0.25, 0.5, 0.75, 1].forEach(function (v) {
      g.appendChild(svg("line", { x1: L, y1: y(v), x2: W - R, y2: y(v), class: "gridline" }));
      var lab = svg("text", { x: 4, y: y(v) + 3, class: "label" });
      lab.textContent = Math.round(v * 100) + "%";
      g.appendChild(lab);
    });
    g.appendChild(svg("line", { x1: L, y1: T + ih, x2: W - R, y2: T + ih, class: "axis" }));
    var floorPts = days.map(function (d, i) { return x(i) + "," + y(d.rolling_floor); }).join(" ");
    var medPts = days.map(function (d, i) { return x(i) + "," + y(d.rolling_median); }).join(" ");
    g.appendChild(svg("polyline", { points: medPts, class: "line-median" }));
    g.appendChild(svg("polyline", { points: floorPts, class: "line-floor" }));
    days.forEach(function (d, i) {
      var c1 = svg("circle", { cx: x(i), cy: y(d.rolling_median), r: 3, class: "line-median" });
      c1.appendChild(svg("title")).textContent = d.date + " 中位 " + pct(d.rolling_median);
      g.appendChild(c1);
      var c2 = svg("circle", { cx: x(i), cy: y(d.rolling_floor), r: 2.6, class: "line-floor" });
      c2.appendChild(svg("title")).textContent = d.date + " 底线 " + pct(d.rolling_floor);
      g.appendChild(c2);
      if (i === 0 || i === days.length - 1 || i === Math.floor((days.length - 1) / 2)) {
        var t = svg("text", { x: x(i), y: H - 8, class: "label", "text-anchor": "middle" });
        t.textContent = d.date.slice(5);
        g.appendChild(t);
      }
    });
    var chart = svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "滚动底线与中位趋势" }, g);
    box.appendChild(chart);
  }

  function renderConvergence(c) {
    var box = $("#convergence");
    clear(box);
    var labels = {
      improving: "收敛中", hidden_progress: "隐进步", plateau: "平台期",
      volatile: "波动", insufficient_data: "数据不足"
    };
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "状态" }),
      make("strong", { text: labels[c.status] || c.status || "—" })
    ]));
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "硬缺口斜率" }), make("strong", { text: num(c.hard_gap_slope, 4) })
    ]));
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "执行失误斜率" }), make("strong", { text: num(c.execution_slope, 4) })
    ]));
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "错因计数" }),
      make("strong", { text: (c.hard_gap_count || 0) + " / " + (c.execution_count || 0) })
    ]));
    append(box, make("p", { class: "muted", text: c.explanation || "" }));
  }

  function renderRubric(rubric) {
    var box = $("#rubric-chart");
    clear(box);
    var dims = (rubric && rubric.dimensions) || {};
    var keys = Object.keys(dims);
    if (!keys.length) {
      append(box, make("p", { class: "muted", text: rubric.recommendation || "暂无 Rubric 数据。" }));
      return;
    }
    var W = 620, rowH = 30, H = keys.length * rowH + 20, L = 92, R = 54;
    var iw = W - L - R;
    var g = svg("g");
    keys.forEach(function (k, i) {
      var d = dims[k];
      var norm = d.normalized_mean === undefined ? (d.mean / (d.scale || 1)) : d.normalized_mean;
      var y = 10 + i * rowH;
      var lab = svg("text", { x: 0, y: y + 14, class: "label" });
      lab.textContent = k;
      g.appendChild(lab);
      g.appendChild(svg("rect", { x: L, y: y + 3, width: iw, height: 14, rx: 7, fill: "var(--line)", opacity: 0.45 }));
      g.appendChild(svg("rect", { x: L, y: y + 3, width: Math.max(2, iw * Math.max(0, Math.min(1, norm))), height: 14,
        rx: 7, class: "bar" }));
      var val = svg("text", { x: L + iw + 6, y: y + 15, class: "label" });
      val.textContent = num(d.mean, 2) + "/" + num(d.scale, 0);
      g.appendChild(val);
    });
    box.appendChild(svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "多维 Rubric 滚动均值" }, g));
    if (rubric.weakest_dimension) {
      append(box, make("p", { class: "muted", text: "最弱维度：" + rubric.weakest_dimension + "。" + (rubric.recommendation || "") }));
    }
  }

  function renderCalibration(cal) {
    var box = $("#calibration-chart");
    if (!box) return;
    clear(box);
    var status = cal.status || "insufficient_data";
    var labels = {
      ok: "校准良好", overconfident: "过自信", underconfident: "欠自信",
      insufficient_data: "数据不足"
    };
    var tagClass = status === "ok" ? "tag-ok" : (status === "insufficient_data" ? "tag" : "tag-hard");
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "状态" }),
      make("strong", { class: tagClass, text: labels[status] || status })
    ]));
    if (cal.predicted_score === null || cal.predicted_score === undefined ||
        cal.actual_score === null || cal.actual_score === undefined) {
      append(box, make("p", { class: "muted", text: cal.explanation || "缺少预测分或盲测汇总。" }));
      return;
    }
    var W = 520, H = 86, L = 92, R = 54, barH = 17;
    var iw = W - L - R;
    var x = function (v) { return L + Math.max(0, Math.min(100, v)) / 100 * iw; };
    var g = svg("g");
    [0, 50, 100].forEach(function (v) {
      g.appendChild(svg("line", { x1: x(v), y1: 4, x2: x(v), y2: H - 18, class: "gridline" }));
      var lab = svg("text", { x: x(v), y: H - 4, class: "label", "text-anchor": "middle" });
      lab.textContent = v + "%";
      g.appendChild(lab);
    });
    [["预测", cal.predicted_score, 8, "bar-warn"], ["盲测", cal.actual_score, 32, "bar"]].forEach(function (row) {
      var lab = svg("text", { x: 0, y: row[2] + barH - 3, class: "label" });
      lab.textContent = row[0];
      g.appendChild(lab);
      g.appendChild(svg("rect", { x: L, y: row[2], width: iw, height: barH, rx: 5,
        fill: "var(--line)", opacity: 0.4 }));
      g.appendChild(svg("rect", { x: L, y: row[2], width: Math.max(1, x(Number(row[1])) - L),
        height: barH, rx: 5, class: row[3] }));
      var val = svg("text", { x: W - R + 6, y: row[2] + barH - 3, class: "label" });
      val.textContent = num(row[1], 1);
      g.appendChild(val);
    });
    box.appendChild(svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "预测分与盲测实得分的校准对比" }, g));
    append(box, make("p", { class: "muted", text: "预测 " + num(cal.predicted_score, 1) +
      " / 盲测 " + num(cal.actual_score, 1) + "，差值 " + (cal.diff > 0 ? "+" : "") +
      num(cal.diff, 1) + " 分（阈值 ±" + num(cal.threshold, 0) + "）。" + (cal.explanation || "") }));
  }

  function download(name, text, mime) {
    var blob = new Blob([text], { type: mime || "text/plain;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = make("a", { href: url, download: name });
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 500);
  }

  function dashboardDays() {
    return (state.dashboard && state.dashboard.diagnostics && state.dashboard.diagnostics.data &&
      state.dashboard.diagnostics.data.trajectory && state.dashboard.diagnostics.data.trajectory.days) || [];
  }

  function exportJson() {
    download("learnforge-diagnostics-" + state.pack + ".json",
      JSON.stringify(state.dashboard ? state.dashboard.diagnostics : {}, null, 2), "application/json");
  }

  function exportCsv() {
    var rows = [["date", "attempts", "accuracy", "rolling_floor", "rolling_median", "rolling_iqr", "band_spread"]];
    dashboardDays().forEach(function (d) {
      rows.push([d.date, d.attempts, d.accuracy, d.rolling_floor, d.rolling_median, d.rolling_iqr, d.band_spread]);
    });
    download("learnforge-trend-" + state.pack + ".csv",
      rows.map(function (r) { return r.join(","); }).join("\n"), "text/csv;charset=utf-8");
  }

  async function copyBriefing() {
    var text = ($("#briefing-text") && $("#briefing-text").textContent) || "";
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        var ta = make("textarea", { style: "position:fixed;left:-9999px" });
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      toast("简报已复制");
    } catch (e) {
      toast("复制失败，请手动选择文本", true);
    }
  }

  // ------------------------------------------------------------ 刷题

  function loadDraft() {
    try {
      var raw = localStorage.getItem("lf.draft." + state.pack);
      return raw ? JSON.parse(raw) : {};
    } catch (e) { return {}; }
  }

  function saveDraft() {
    state.draft = collectAnswers(false);
    try { localStorage.setItem("lf.draft." + state.pack, JSON.stringify(state.draft)); } catch (e) { /* noop */ }
  }

  async function loadQuestions(page) {
    if (!state.pack) return;
    if (page) state.page = page;
    var q = {
      page: state.page, page_size: state.pageSize,
      concept: $("#question-concept") ? $("#question-concept").value.trim() : "",
      type: $("#question-type") ? $("#question-type").value : "",
      q: $("#question-search") ? $("#question-search").value.trim() : ""
    };
    var qs = Object.keys(q).map(function (k) { return k + "=" + encodeURIComponent(q[k]); }).join("&");
    try {
      var data = await api("/api/packs/" + encodeURIComponent(state.pack) + "/questions?" + qs);
      state.questions = data.questions || [];
      state.questionPages = data.pages || 1;
      renderQuestions(data);
    } catch (e) {
      setText($("#question-list"), "题目加载失败：" + e.message);
    }
  }

  function renderQuestions(data) {
    var box = $("#question-list");
    clear(box);
    if (!state.questions.length) {
      append(box, make("p", { class: "muted", text: "没有符合条件的题目。" }));
    }
    state.questions.forEach(function (q) {
      var card = make("div", { class: "q-card", dataset: { qid: q.id } });
      append(card, make("div", { class: "q-meta" }, [
        make("span", { class: "tag", text: q.id }),
        make("span", { class: "tag", text: TYPE_LABELS[q.type] || q.type }),
        make("span", { class: "tag", text: (q.score || 0) + " 分" }),
        (q.concept || []).map(function (c) { return make("span", { class: "tag", text: c }); })
      ]));
      append(card, make("p", { class: "q-stem", text: q.stem || "" }));
      var opts = q.options || {};
      if (q.type === "choice" && Object.keys(opts).length) {
        Object.keys(opts).forEach(function (k) {
          var input = make("input", { type: "radio", name: "q-" + q.id, value: k });
          input.addEventListener("change", saveDraft);
          append(card, make("label", { class: "option" }, [input, make("span", { text: k + ". " + opts[k] })]));
        });
      } else if (q.type === "judge") {
        var sel = make("select", { class: "input", "data-judge": q.id });
        append(sel, [make("option", { value: "", text: "请选择" }), make("option", { value: "true", text: "对" }),
          make("option", { value: "false", text: "错" })]);
        sel.addEventListener("change", saveDraft);
        append(card, sel);
      } else if (q.type === "calc") {
        var keys = q.answer_keys || [];
        var row = make("div", { class: "answer-row" });
        if (keys.length) {
          keys.forEach(function (k) {
            var input = make("input", { class: "input", "data-key": k, placeholder: k });
            input.addEventListener("input", saveDraft);
            append(row, make("label", { text: k }, input));
          });
        } else {
          var raw = make("input", { class: "input", "data-key": "_", placeholder: "按题目要求作答" });
          raw.addEventListener("input", saveDraft);
          append(row, raw);
        }
        append(card, row);
      } else if (q.type === "fill") {
        var fill = make("input", { class: "input", "data-fill": q.id, placeholder: "多空用 | 分隔" });
        fill.addEventListener("input", saveDraft);
        append(card, fill);
      } else if (q.type === "sandbox") {
        append(card, make("p", { class: "muted", text: "请在下方沙箱实操台运行代码后，把通过的代码粘贴到此处提交。" }));
        var code = make("textarea", { class: "textarea textarea-sm", "data-sandbox-answer": q.id });
        code.addEventListener("input", saveDraft);
        append(card, code);
      } else if (q.type === "sql") {
        var sqlTa = make("textarea", {
          class: "textarea textarea-sm",
          "data-text": q.id,
          placeholder: "输入 SQL 查询语句（引擎会在教材与边界双数据集上实跑判分）"
        });
        sqlTa.addEventListener("input", saveDraft);
        append(card, sqlTa);
      } else {
        var ph = (q.type === "short" || q.type === "essay")
          ? "输入作答内容（支持点上方符号条插入 π/σ/⋈ 等符号；主观题交卷后进入 AI 批改或复制导入，不会阻塞客观题）"
          : "输入作答内容";
        var txt = make("textarea", { class: "textarea textarea-sm", "data-text": q.id, placeholder: ph });
        txt.addEventListener("input", saveDraft);
        append(card, txt);
      }
      box.appendChild(card);
    });
    setText($("#question-page-info"), "第 " + data.page + " / " + data.pages + " 页 · 共 " + data.total + " 题");
    applyDraft();
  }

  function applyDraft() {
    $$("#question-list .q-card").forEach(function (card) {
      var qid = card.dataset.qid;
      var given = state.draft[qid];
      if (given === undefined) return;
      if (typeof given === "string") {
        var ta = $("[data-text='" + qid + "']", card) || $("[data-sandbox-answer='" + qid + "']", card) ||
          $("[data-fill='" + qid + "']", card);
        if (ta) ta.value = given;
        return;
      }
      if (given && typeof given === "object") {
        if (given.choice) {
          var radio = $("input[type=radio][value='" + given.choice + "']", card);
          if (radio) radio.checked = true;
        }
        if (given.judge !== undefined) {
          var js = $("[data-judge]", card);
          if (js) js.value = given.judge ? "true" : "false";
        }
        Object.keys(given).forEach(function (k) {
          if (k === "choice" || k === "judge") return;
          var inp = $("[data-key='" + k + "']", card);
          if (inp) inp.value = given[k];
        });
      }
    });
  }

  function collectAnswers(onlyNonEmpty) {
    var out = {};
    $$("#question-list .q-card").forEach(function (card) {
      var qid = card.dataset.qid;
      var radio = $("input[type=radio]:checked", card);
      if (radio) { out[qid] = { choice: radio.value }; return; }
      var judge = $("[data-judge]", card);
      if (judge && judge.value) { out[qid] = { judge: judge.value === "true" }; return; }
      var keys = $$("[data-key]", card);
      if (keys.length) {
        var obj = {};
        var any = false;
        keys.forEach(function (k) { if (k.value.trim() !== "") { obj[k.dataset.key] = k.value.trim(); any = true; } });
        if (any || !onlyNonEmpty) out[qid] = obj;
        return;
      }
      var fill = $("[data-fill]", card) || $("[data-text]", card) || $("[data-sandbox-answer]", card);
      if (fill) {
        if (fill.value.trim() !== "" || !onlyNonEmpty) out[qid] = fill.value;
      }
    });
    return out;
  }

  function toAnswerList(draft) {
    return Object.keys(draft).map(function (qid) {
      var g = draft[qid];
      if (g && g.choice) return { q: qid, given: g.choice };
      if (g && g.judge !== undefined) return { q: qid, given: g.judge ? "对" : "错" };
      return { q: qid, given: g };
    });
  }

  async function copyPlainText(text, okMsg) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        var ta = make("textarea", { style: "position:fixed;left:-9999px" });
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      toast(okMsg || "已复制");
    } catch (e) {
      toast("复制失败，请手动选择文本", true);
    }
  }

  function parseAiGradeReply(text) {
    var raw = String(text || "");
    var score = null;
    var m1 = raw.match(/得分率\s*[:：]\s*([01](?:\.\d+)?)/);
    if (m1) score = parseFloat(m1[1]);
    if (score === null) {
      var m2 = raw.match(/(\d+(?:\.\d+)?)\s*%/);
      if (m2) score = Math.max(0, Math.min(1, parseFloat(m2[1]) / 100));
    }
    if (score === null) {
      var m3 = raw.match(/得分\s*[:：]\s*(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)/);
      if (m3 && parseFloat(m3[2]) > 0) score = Math.max(0, Math.min(1, parseFloat(m3[1]) / parseFloat(m3[2])));
    }
    var mc = raw.match(/错因\s*[:：]\s*(concept|confusion|reading|calc|procedure|time|format)/i);
    return { score: score, cause: mc ? mc[1].toLowerCase() : null };
  }

  function renderSubjectiveCards(box, subjAnswers) {
    subjAnswers.forEach(function (item) {
      var card = make("div", { class: "q-card subj-card" });
      append(card, make("div", { class: "q-meta" }, [
        make("span", { class: "tag", text: item.q }),
        make("span", { class: "tag tag-exec", text: "主观题 · 待 AI 批改" })
      ]));
      append(card, make("div", { class: "muted", text: "你的作答：" + String(item.given || "").slice(0, 160) }));
      var status = make("div", { class: "muted", text: "点击下方按钮：已配 API Key 时自动由 AI 批改入账；未配 Key 时生成可复制提示词，粘贴任意免费 AI 的回复即可自动录入。" });
      var promptBox = make("pre", { class: "preview", hidden: true });
      var copyBtn = make("button", { class: "btn btn-small", type: "button", text: "复制提示词给免费 AI", hidden: true });
      var importWrap = make("div", { class: "stack", hidden: true });
      var replyTa = make("textarea", {
        class: "textarea textarea-sm",
        placeholder: "把 AI 的批改回复粘贴到这里（含“得分率: 0.8”或“80%”，可选“错因: concept”），点击自动录入"
      });
      var importBtn = make("button", { class: "btn btn-small btn-primary", type: "button", text: "解析 AI 批改并入账" });
      importBtn.addEventListener("click", async function () {
        var parsed = parseAiGradeReply(replyTa.value);
        if (parsed.score === null || isNaN(parsed.score) || parsed.score < 0 || parsed.score > 1) {
          toast("未在粘贴内容里识别到 0~1 得分率或百分比（如“得分率: 0.8”）", true);
          return;
        }
        try {
          await api("/api/call", {
            method: "POST",
            body: {
              name: "lf_grade_subjective",
              arguments: {
                q: item.q, score: parsed.score, given: String(item.given || ""),
                cause: parsed.cause, feedback: replyTa.value.slice(0, 500)
              }
            }
          });
          setText(status, "已录入主观题批改：得分率 " + Math.round(parsed.score * 100) + "%" +
            (parsed.cause ? "，错因 " + parsed.cause : ""));
          importBtn.disabled = true;
          toast("已记入账本：" + item.q);
        } catch (e) {
          toast("录入失败：" + e.message, true);
        }
      });
      append(importWrap, [replyTa, make("div", { class: "row" }, [importBtn])]);

      var aiBtn = make("button", { class: "btn btn-small btn-primary", type: "button", text: "AI 批改 / 生成提示词" });
      aiBtn.addEventListener("click", async function () {
        aiBtn.disabled = true;
        setText(status, "正在请求 AI 批改或生成提示词…");
        try {
          var res = await api("/api/explain", {
            method: "POST",
            body: { mode: "grade", q: item.q, text: String(item.given || "") }
          });
          if (res.text) {
            setText(status, "AI 已完成批改：");
            promptBox.hidden = false;
            setText(promptBox, res.text);
            toast("AI 批改完成");
          } else if (res.prompt) {
            setText(status, res.note || "未配置 API Key：复制下面提示词发给任意 AI，再把回复贴回下方自动入账。");
            promptBox.hidden = false;
            setText(promptBox, res.prompt);
            copyBtn.hidden = false;
            importWrap.hidden = false;
            copyBtn.onclick = function () { copyPlainText(res.prompt, "批改提示词已复制"); };
          }
        } catch (e) {
          setText(status, "请求失败：" + e.message);
        } finally {
          aiBtn.disabled = false;
        }
      });

      append(card, [make("div", { class: "row" }, [aiBtn, copyBtn]), status, promptBox, importWrap]);
      box.appendChild(card);
    });
  }

  async function submitAnswers() {
    if (state.submitting) return;
    var draft = collectAnswers(true);
    var answers = toAnswerList(draft);
    if (!answers.length) { toast("还没有作答", true); return; }
    var qMap = {};
    state.questions.forEach(function (q) { qMap[q.id] = q; });
    var objAnswers = [];
    var subjAnswers = [];
    answers.forEach(function (a) {
      var q = qMap[a.q];
      if (q && (q.type === "short" || q.type === "essay")) subjAnswers.push(a);
      else objAnswers.push(a);
    });
    state.submitting = true;
    var btn = $("#submit-answers");
    if (btn) btn.disabled = true;
    var box = $("#session-output");
    setText(box, "提交中…");
    try {
      clear(box);
      if (objAnswers.length) {
        var sig = state.pack + "|" + JSON.stringify(objAnswers);
        if (!state.pendingKey || state.pendingSig !== sig) {
          state.pendingKey = uuid();
          state.pendingSig = sig;
        }
        var r = await api("/api/sessions", {
          method: "POST",
          headers: { "Idempotency-Key": state.pendingKey },
          body: { answers: objAnswers, pack: state.pack }
        });
        saveDraft();
        renderSession(box, r.data);
        toast("客观题已判分：" + (r.data.total_score || 0) + "/" + (r.data.total_max || 0) +
          (subjAnswers.length ? "；" + subjAnswers.length + " 道主观题待 AI 批改" : ""));
      } else {
        saveDraft();
        toast(subjAnswers.length + " 道主观题已就绪，请点 AI 批改或复制提示词");
      }
      if (subjAnswers.length) renderSubjectiveCards(box, subjAnswers);
    } catch (e) {
      setText(box, "提交失败：" + e.message);
    } finally {
      state.submitting = false;
      if (btn) btn.disabled = false;
    }
  }

  function renderSession(box, data) {
    clear(box);
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "会话 " + (data.session_id || "") }),
      make("strong", { text: (data.total_score || 0) + " / " + (data.total_max || 0) + " 分" })
    ]));
    (data.results || []).forEach(function (r) {
      var ok = r.status === "correct";
      var row = make("div", { class: "q-card" }, [
        make("div", { class: "q-meta" }, [
          make("span", { class: "tag", text: r.q }),
          make("span", { class: "tag " + (ok ? "tag-ok" : "tag-hard"), text: ok ? "正确" : "错误" })
        ]),
        make("div", { text: (r.feedback || "") + " 得分 " + (r.score == null ? "—" : r.score) })
      ]);
      if (!ok) {
        var sel = make("select", { class: "input" });
        append(sel, make("option", { value: "", text: "选择错因" }));
        var causes = ["concept", "confusion", "procedure", "reading", "calc", "time", "format"];
        var names = { concept: "概念不懂", confusion: "概念记混", procedure: "步骤遗漏", reading: "审题错",
          calc: "计算错", time: "超时", format: "格式不规范" };
        causes.forEach(function (c) { append(sel, make("option", { value: c, text: names[c] + " (" + c + ")" })); });
        var btn = make("button", { class: "btn btn-small", type: "button", text: "标注" });
        btn.addEventListener("click", async function () {
          if (!sel.value) { toast("请选择错因", true); return; }
          try {
            await api("/api/call", { method: "POST", body: { name: "lf_tag_error",
              arguments: { q: r.q, cause: sel.value, detail: "" } } });
            btn.disabled = true;
            toast("已记录错因 " + sel.value);
          } catch (e) { toast("标注失败：" + e.message, true); }
        });
        append(row, make("div", { class: "cause-row" }, [sel, btn]));
      }
      box.appendChild(row);
    });
  }

  async function loadBlueprint() {
    var box = $("#blueprint-output");
    setText(box, "计算蓝图…");
    try {
      var r = await api("/api/call", { method: "POST", body: { name: "lf_blueprint",
        arguments: { pack: state.pack } } });
      setText(box, r.text || "蓝图已生成");
    } catch (e) {
      setText(box, "蓝图失败：" + e.message);
    }
  }

  // ------------------------------------------------------------ 语块

  async function loadChunks() {
    if (!state.pack) return;
    try {
      var data = await api("/api/packs/" + encodeURIComponent(state.pack) + "/chunks");
      setText($("#chunk-count"), (data.count || 0) + " 张");
      renderChunks(data.chunks || []);
    } catch (e) {
      setText($("#chunk-list"), "语块加载失败：" + e.message);
    }
  }

  function renderChunks(cards) {
    var box = $("#chunk-list");
    clear(box);
    if (!cards.length) { append(box, make("p", { class: "muted", text: "暂无语块卡。" })); return; }
    cards.forEach(function (c) {
      var card = make("div", { class: "chunk-card" });
      append(card, make("div", { class: "q-meta" }, [
        make("span", { class: "tag", text: c.id }),
        make("span", { class: "tag", text: c.lang }),
        (c.concepts || []).map(function (x) { return make("span", { class: "tag", text: x }); })
      ]));
      append(card, make("p", { class: "q-stem", text: c.sentence || "" }));
      append(card, make("div", { text: "语块：" + (c.chunk || "") }));
      if (c.lang && c.lang.indexOf("de") === 0) {
        append(card, make("div", { class: "muted", text: "冠词 " + (c.article || "—") +
          " · 复数 " + (c.plural || "—") + " · " + (c.case_hint || "") }));
      }
      if (c.lang && c.lang.indexOf("en") === 0) {
        append(card, make("div", { class: "muted", text: "同义：" + ((c.paraphrases || []).join(" / ") || "—") +
          " · 语域 " + (c.register || "—") }));
      }
      if (c.audio_ref && c.audio_ref.uri) {
        append(card, make("div", { class: "muted", text: "音频：" + c.audio_ref.uri + " [" +
          c.audio_ref.start_s + "s – " + c.audio_ref.end_s + "s]" }));
      }
      if (c.review_state) {
        append(card, make("div", { class: "muted", text: "FSRS：到期 " + (c.due || "—") +
          " · 难度 " + (c.review_state.difficulty == null ? "—" : c.review_state.difficulty) +
          " · 复习 " + (c.review_state.reps || 0) + " 次" }));
      }
      var row = make("div", { class: "row" });
      [1, 2, 3, 4].forEach(function (rating) {
        var b = make("button", { class: "btn btn-small", type: "button", text: "评分 " + rating });
        b.addEventListener("click", async function () {
          try {
            await api("/api/packs/" + encodeURIComponent(state.pack) + "/chunks/grade", {
              method: "POST", body: { chunk_id: c.id, rating: rating, idempotency_key: uuid() }
            });
            toast("已评分 " + c.id);
            loadChunks();
          } catch (e) { toast("评分失败：" + e.message, true); }
        });
        row.appendChild(b);
      });
      append(card, row);
      box.appendChild(card);
    });
  }

  async function reviewChunks() {
    try {
      var r = await api("/api/packs/" + encodeURIComponent(state.pack) + "/chunks/review", {
        method: "POST", body: { count: 10 }
      });
      renderChunks(r.data.chunks || []);
      toast("到期 " + r.data.due_count + " 张，本次 " + r.data.count + " 张");
    } catch (e) { toast("取卡失败：" + e.message, true); }
  }

  // ------------------------------------------------------------ 沙箱

  function sandboxDraft() {
    try {
      var raw = localStorage.getItem("lf.sandbox.draft");
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  }

  function saveSandboxDraft() {
    try {
      localStorage.setItem("lf.sandbox.draft", JSON.stringify({
        kind: $("#sandbox-kind").value,
        code: $("#sandbox-code").value,
        fixtures: $("#sandbox-fixtures").value,
        expected: $("#sandbox-expected").value
      }));
    } catch (e) { /* noop */ }
  }

  function applyPreset(valid) {
    var kind = $("#sandbox-kind").value;
    if (kind === "python") {
      if (valid) {
        $("#sandbox-code").value = "def f(x):\n    return x * 2\n";
        state.sandboxCases = [{ fn: "f", args: [3], expected: 6 }, { fn: "f", args: [5], expected: 10 }];
        $("#sandbox-fixtures").value = "{}";
        $("#sandbox-expected").value = "";
        $("#sandbox-output").textContent = "Python 合法预设：定义 f(x)=x*2，用例 f(3)=6、f(5)=10。";
      } else {
        $("#sandbox-code").value = "import os\nos.system('id')\n";
        state.sandboxCases = [];
        $("#sandbox-output").textContent = "Python 非法预设：导入 os 会被 AST 白名单拦截。";
      }
    } else {
      if (valid) {
        $("#sandbox-code").value = "grep -i error app.log | wc -l";
        $("#sandbox-fixtures").value = JSON.stringify({ "app.log": "Error one\nok\nerror two\n" }, null, 2);
        $("#sandbox-expected").value = "2";
        $("#sandbox-output").textContent = "Shell 合法预设：grep -i | wc -l 期望输出 2。";
      } else {
        $("#sandbox-code").value = "cat /etc/passwd";
        $("#sandbox-fixtures").value = "{}";
        $("#sandbox-expected").value = "";
        $("#sandbox-output").textContent = "Shell 非法预设：绝对路径会被拦截。";
      }
    }
    saveSandboxDraft();
  }

  async function runSandbox() {
    var out = $("#sandbox-output");
    var kind = $("#sandbox-kind").value;
    var body = { kind: kind };
    try {
      if (kind === "python") {
        body.code = $("#sandbox-code").value;
        body.test_cases = state.sandboxCases || [{ expr: "1 + 1", expected: 2 }];
      } else {
        body.command = $("#sandbox-code").value;
        body.fixture_files = JSON.parse($("#sandbox-fixtures").value || "{}");
        body.expected_stdout = $("#sandbox-expected").value;
      }
      var r = await api("/api/sandbox/run", { method: "POST", body: body });
      renderSandbox(out, r.data || {});
    } catch (e) {
      setText(out, "沙箱运行失败：" + e.message);
    }
  }

  function renderSandbox(box, r) {
    clear(box);
    append(box, make("div", { class: "stat-line" }, [
      make("span", { text: "结果" }),
      make("strong", { class: r.correct ? "result-ok" : "result-bad",
        text: (r.correct ? "通过" : "未通过") + " " + (r.passed_cases || 0) + "/" + (r.total_cases || 0) })
    ]));
    if (r.blocked_reason) append(box, make("div", { class: "banner banner-danger", text: "拦截：" + r.blocked_reason }));
    if (r.error) append(box, make("div", { class: "muted", text: "错误：" + r.error }));
    if (r.stdout) append(box, make("pre", { class: "preview", text: "stdout:\n" + r.stdout }));
    if (r.stderr) append(box, make("pre", { class: "preview", text: "stderr:\n" + r.stderr }));
    (r.results || []).forEach(function (x) {
      append(box, make("div", { class: "muted", text: "#" + x.index + (x.passed ? " ✓" : " ✗") +
        " expected=" + JSON.stringify(x.expected) + " actual=" + JSON.stringify(x.actual) +
        (x.error ? " error=" + x.error : "") }));
    });
  }

  // ------------------------------------------------------------ 审计 / A/B / 导出

  async function loadAudit() {
    if (!state.pack) return;
    var pack = state.pack;
    try {
      var results = await Promise.all([
        api("/api/packs/" + encodeURIComponent(pack) + "/provenance"),
        api("/api/packs/" + encodeURIComponent(pack) + "/skills-ab"),
        api("/api/packs/" + encodeURIComponent(pack) + "/tiers")
      ]);
      if (pack !== state.pack) return;
      renderAudit(results[0]);
      renderAB(results[1]);
      applyTiers(results[2]);
    } catch (e) {
      setText($("#audit-summary"), "审计加载失败：" + e.message);
    }
  }

  function renderAudit(a) {
    var box = $("#audit-summary");
    clear(box);
    setText($("#audit-score"), "完整性 " + num(a.integrity_score, 2));
    [["条目 / 独立来源", (a.total || 0) + " / " + (a.unique_sources || 0)],
      ["未核验", a.unverified_count || 0], ["降级", a.downgraded_count || 0],
      ["商业来源", a.commercial_count || 0], ["含反证", a.with_counter_evidence || 0]
    ].forEach(function (pair) {
      append(box, make("div", { class: "stat-line" }, [
        make("span", { text: pair[0] }), make("strong", { text: String(pair[1]) })
      ]));
    });
    var dl = $("#audit-downgrades");
    clear(dl);
    (a.downgraded_entries || []).forEach(function (d) {
      append(dl, make("div", { class: "audit-card" }, [
        make("div", { class: "q-meta" }, [
          make("span", { class: "tag", text: d.id || "?" }),
          make("span", { class: "tag tag-hard", text: (d.original_evidence_level || "?") + " → " + (d.evidence_level || "?") })
        ]),
        make("strong", { text: d.title || "" }),
        make("div", { class: "muted", text: "降级原因：" + (d.downgrade_reason || "未标注") })
      ]));
    });
    var cg = $("#conflict-groups");
    clear(cg);
    (a.conflict_groups || []).forEach(function (g) {
      var card = make("div", { class: "audit-card" });
      append(card, make("div", { class: "q-meta" }, [
        make("span", { class: "tag", text: g.concept || "?" }),
        make("span", { class: "tag " + (g.conflict ? "tag-hard" : "tag-ok"), text: g.conflict ? "冲突" : "一致" })
      ]));
      var split = make("div", { class: "split" });
      var left = make("div", { class: "side" }, make("h4", { text: "支持观点" }));
      (g.supports || []).forEach(function (s) {
        append(left, make("div", { class: "bullet", text: "[" + (s.source_type || "?") + "/" + (s.evidence_level || "?") +
          "] " + (s.title || "") + " — " + (s.claim || "") }));
      });
      var right = make("div", { class: "side" }, make("h4", { text: "反证 / 适用前提" }));
      if (!(g.counters || []).length) append(right, make("div", { class: "muted", text: "无" }));
      (g.counters || []).forEach(function (c) {
        (c.counter_evidence || []).forEach(function (x) { append(right, make("div", { class: "bullet", text: "反例：" + x })); });
        (c.applicability_conditions || []).forEach(function (x) { append(right, make("div", { class: "bullet", text: "前提：" + x })); });
      });
      append(split, [left, right]);
      append(card, split);
      cg.appendChild(card);
    });
  }

  function renderAB(r) {
    var chart = $("#ab-chart");
    var list = $("#ab-list");
    clear(chart); clear(list);
    var skills = Object.keys((r.data && r.data.skills) || {}).sort();
    if (!skills.length) {
      append(chart, make("p", { class: "muted", text: "尚无技能 A/B 数据。" }));
      return;
    }
    var W = 700, rowH = 34, H = skills.length * rowH + 30, L = 150, R = 30;
    var iw = W - L - R;
    var clamp = function (v) { return Math.max(-1, Math.min(1, v)); };
    var x = function (v) { return L + (clamp(v) + 1) / 2 * iw; };
    var g = svg("g");
    g.appendChild(svg("line", { x1: x(0), y1: 6, x2: x(0), y2: H - 20, class: "axis" }));
    [-1, -0.5, 0.5, 1].forEach(function (v) {
      var lab = svg("text", { x: x(v), y: H - 4, class: "label", "text-anchor": "middle" });
      lab.textContent = v;
      g.appendChild(lab);
    });
    skills.forEach(function (sid, i) {
      var s = r.data.skills[sid];
      var y = 18 + i * rowH;
      var name = svg("text", { x: 0, y: y + 4, class: "label" });
      name.textContent = (s.title || sid).slice(0, 18);
      g.appendChild(name);
      var e = s.ab && s.ab.effect;
      if (e === null || e === undefined) {
        var na = svg("text", { x: L, y: y + 4, class: "label" });
        na.textContent = "inconclusive（样本不足/CI 跨 0）";
        g.appendChild(na);
      } else {
        var ci = s.ab.ci95 || [e, e];
        g.appendChild(svg("line", { x1: x(ci[0]), y1: y, x2: x(ci[1]), y2: y, class: "err" }));
        g.appendChild(svg("circle", { cx: x(e), cy: y, r: 6, class: (s.ab.conclusion === "winner" ? "bar" : "bar-warn") }));
        var val = svg("text", { x: W - R + 4, y: y + 4, class: "label" });
        val.textContent = (e >= 0 ? "+" : "") + num(e, 3);
        g.appendChild(val);
      }
      append(list, make("div", { class: "stat-line" }, [
        make("span", { text: sid + " · " + (s.lifecycle || "") + " · " +
          ((s.ab && s.ab.conclusion) || "inconclusive") }),
        make("strong", { text: (s.utility == null ? "效用 —" : "效用 " + num(s.utility, 3)) +
          " · p=" + (s.ab && s.ab.p_adjusted != null ? num(s.ab.p_adjusted, 4) : "—") })
      ]));
    });
    chart.appendChild(svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "技能 A/B 效用与 95% 置信区间" }, g));
  }

  function applyTiers(data) {
    state.tierEtag = data.etag;
    state.tierConcepts = data.concepts || [];
    var sel = $("#tier-concept");
    clear(sel);
    state.tierConcepts.forEach(function (c) {
      append(sel, make("option", { value: c.id, text: c.name + " (" + c.id + ")" }));
    });
    syncTierFields();
    setText($("#tier-status"), "已加载 ETag：" + data.etag);
  }

  function syncTierFields() {
    state.tierEditing = true;
    var cid = $("#tier-concept").value;
    var c = state.tierConcepts.find(function (x) { return x.id === cid; });
    if (!c) return;
    $("#tier-value").value = c.tier || "core";
    $("#tier-note").value = c.lookup_note || "";
  }

  async function saveTier() {
    var cid = $("#tier-concept").value;
    if (!cid) return;
    var status = $("#tier-status");
    setText(status, "保存中…");
    try {
      var r = await api("/api/packs/" + encodeURIComponent(state.pack) + "/tiers/" + encodeURIComponent(cid), {
        method: "PUT",
        headers: { "If-Match": state.tierEtag },
        body: { tier: $("#tier-value").value, lookup_note: $("#tier-note").value }
      });
      state.tierEtag = r.etag;
      setText(status, "已保存；新 ETag " + r.etag);
      toast("分层已更新：" + cid);
    } catch (e) {
      if (e.status === 412 && e.body && e.body.etag) state.tierEtag = e.body.etag;
      var failure = "保存失败（" + e.status + "）：" + e.message + "；已刷新 ETag";
      toast("ETag 冲突，请重试", true);
      try {
        var fresh = await api("/api/packs/" + encodeURIComponent(state.pack) + "/tiers");
        applyTiers(fresh);
      } catch (e2) { /* noop */ }
      setText(status, failure);
      state.tierEditing = false;
    }
  }

  async function exportNotebook() {
    var pre = $("#export-preview");
    setText(pre, "导出中…");
    try {
      var r = await api("/api/packs/" + encodeURIComponent(state.pack) + "/export/notebooklm", {
        method: "POST", body: {}
      });
      setText(pre, JSON.stringify(r.data.manifest || r.data, null, 2));
      toast("已导出 NotebookLM 离线包");
    } catch (e) {
      setText(pre, "导出失败：" + e.message);
    }
  }

  // ------------------------------------------------------------ 绑定

  function openHelp() {
    var m = $("#help-modal");
    if (!m) return;
    state.helpReturnFocus = document.activeElement;
    m.hidden = false;
    var c = $("#help-close");
    if (c) c.focus();
  }

  function closeHelp() {
    var m = $("#help-modal");
    if (!m || m.hidden) return;
    m.hidden = true;
    if (state.helpReturnFocus && state.helpReturnFocus.focus) state.helpReturnFocus.focus();
  }

  function init() {
    initTheme();
    $$(".tab").forEach(function (t) {
      t.addEventListener("click", function () { switchView(t.dataset.view); });
    });
    $("#pack-select").addEventListener("change", onPackChange);
    $("#window-select").addEventListener("change", function () {
      state.window = parseInt($("#window-select").value, 10) || 5;
      loadDashboard();
    });
    $("#theme-toggle").addEventListener("click", function () {
      applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);
    });
    $("#help-btn").addEventListener("click", openHelp);
    $("#help-close").addEventListener("click", closeHelp);
    $("#help-modal").addEventListener("click", function (ev) {
      if (ev.target === $("#help-modal")) closeHelp();
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { closeHelp(); return; }
      if (ev.key === "?" && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
        var tag = (document.activeElement && document.activeElement.tagName) || "";
        if (tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") openHelp();
      }
    });
    $("#copy-briefing").addEventListener("click", copyBriefing);
    $("#dashboard-export-json").addEventListener("click", exportJson);
    $("#dashboard-export-csv").addEventListener("click", exportCsv);

    function triggerFilterSoon() {
      if (state.filterTimer) clearTimeout(state.filterTimer);
      state.filterTimer = setTimeout(function () { state.page = 1; loadQuestions(1); }, 260);
    }
    $("#question-search-btn").addEventListener("click", function () { state.page = 1; loadQuestions(1); });
    $("#question-type").addEventListener("change", function () { state.page = 1; loadQuestions(1); });
    ["#question-concept", "#question-search"].forEach(function (sel) {
      var el = $(sel);
      if (!el) return;
      el.addEventListener("input", triggerFilterSoon);
      el.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") { ev.preventDefault(); state.page = 1; loadQuestions(1); }
      });
    });
    document.addEventListener("focusin", function (ev) {
      var t = ev.target;
      if (t && (t.tagName === "TEXTAREA" || (t.tagName === "INPUT" && t.type !== "radio" && t.type !== "checkbox"))) {
        state.lastInput = t;
      }
    });
    $$(".sym-btn").forEach(function (b) {
      b.addEventListener("mousedown", function (ev) { ev.preventDefault(); });
      b.addEventListener("click", function () {
        var sym = b.dataset.sym || "";
        var target = state.lastInput;
        if (!target || !document.body.contains(target)) {
          target = $("#question-list textarea, #question-list input[type=text], #question-list input:not([type])");
        }
        if (!target) { copyPlainText(sym, "已复制符号 " + sym); return; }
        var start = target.selectionStart != null ? target.selectionStart : target.value.length;
        var end = target.selectionEnd != null ? target.selectionEnd : start;
        target.value = target.value.slice(0, start) + sym + target.value.slice(end);
        target.focus();
        if (target.setSelectionRange) target.setSelectionRange(start + sym.length, start + sym.length);
        target.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
    $("#blueprint-btn").addEventListener("click", loadBlueprint);
    $("#question-prev").addEventListener("click", function () {
      if (state.page > 1) loadQuestions(state.page - 1);
    });
    $("#question-next").addEventListener("click", function () {
      if (state.page < state.questionPages) loadQuestions(state.page + 1);
    });
    $("#submit-answers").addEventListener("click", submitAnswers);
    $("#chunk-review-btn").addEventListener("click", reviewChunks);

    $("#sandbox-kind").addEventListener("change", function () {
      saveSandboxDraft();
      applyPreset(true);
    });
    $("#preset-ok").addEventListener("click", function () { applyPreset(true); });
    $("#preset-bad").addEventListener("click", function () { applyPreset(false); });
    $("#sandbox-run").addEventListener("click", runSandbox);
    ["#sandbox-code", "#sandbox-fixtures", "#sandbox-expected"].forEach(function (sel) {
      $(sel).addEventListener("input", saveSandboxDraft);
    });

    $("#tier-concept").addEventListener("change", syncTierFields);
    $("#tier-save").addEventListener("click", saveTier);
    $("#export-btn").addEventListener("click", exportNotebook);

    var sd = sandboxDraft();
    if (sd) {
      if (sd.kind) $("#sandbox-kind").value = sd.kind;
      if (sd.code) $("#sandbox-code").value = sd.code;
      if (sd.fixtures) $("#sandbox-fixtures").value = sd.fixtures;
      if (sd.expected) $("#sandbox-expected").value = sd.expected;
    } else {
      applyPreset(true);
    }

    window.addEventListener("unhandledrejection", function (ev) {
      ev.preventDefault();
      toast("操作失败：" + (ev.reason && ev.reason.message ? ev.reason.message : ev.reason), true);
    });

    connectSSE();
    loadPacks().catch(function (e) {
      setText($("#briefing-text"), "初始化失败：" + e.message);
      toast("初始化失败：" + e.message, true);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();