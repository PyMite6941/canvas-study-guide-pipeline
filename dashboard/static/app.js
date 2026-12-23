"use strict";
const $ = (s, el = document) => el.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined) n.append(c.nodeType ? c : String(c));
  return n;
};

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) {
    init.body = JSON.stringify(opts.body);
    init.headers["Content-Type"] = "application/json";
  }
  if (init.method !== "GET") init.headers["X-Requested-With"] = "dashboard";
  const r = await fetch(path, init);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

const fmtTime = (iso) => {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  return sameDay ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
                 : d.toLocaleDateString([], { month: "short", day: "numeric" }) + " " +
                   d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
};
const kb = (b) => b == null ? "" : b < 1024 ? `${b} B` : `${(b / 1024).toFixed(1)} KB`;

let state = { job: null, logOffset: 0, guides: [] };

function pill(label, cls, title) {
  return el("span", { class: "pill", title: title || "" }, el("span", { class: `dot ${cls}` }), label);
}

function banner(msg, bad) {
  const b = $("#banner");
  if (!msg) { b.classList.add("hidden"); return; }
  b.textContent = msg;
  b.classList.toggle("bad", !!bad);
  b.classList.remove("hidden");
}

async function loadStatus() {
  const s = await api("/api/status");
  const h = $("#health");
  h.replaceChildren();
  const o = s.omniroute;
  if (!o.up) {
    h.append(pill("OmniRoute down", "bad"),
      el("button", { class: "btn small", onclick: startOmni }, "Start OmniRoute"));
  } else if (o.error) {
    h.append(pill(`OmniRoute: ${o.error}`, "warn"));
  } else {
    const combos = o.has_writer && o.has_auditor;
    h.append(pill(`OmniRoute ${o.ms} ms`, combos ? "ok" : "warn",
      combos ? "zdr-writer + zdr-auditor combos present" : "zdr-writer / zdr-auditor combo missing"));
  }
  renderOmni(o, s.tailscale);
  const t = s.tailscale;
  h.append(pill(`Tailscale ${t.backend || "?"}`, t.backend === "Running" ? "ok" : "bad", t.dns_name));
  if (t.funnel && t.funnel.length) {
    banner(`Tailscale Funnel is publishing to the public internet: ${t.funnel.join(", ")}. ` +
           `This dashboard is tailnet-only, but anything listed here is reachable by anyone.`);
  } else banner(null);
  setJob(s.job);
}

async function startOmni() {
  try { await api("/api/omniroute/start", { method: "POST", body: {} }); setTimeout(loadStatus, 6000); }
  catch (e) { alertMsg(e); }
}

function verdictBadge(g) {
  if (!g.source) return el("span", { class: "badge missing" }, "NO SOURCE");
  const v = g.status && g.status.verdict;
  if (!v) return el("span", { class: "badge none" }, "not run");
  return el("span", { class: `badge ${v}`, title: g.status.legacy ? "from an older run (no status file)" : "" }, v);
}

function gradeCell(g) {
  if (!g.grade) return "";
  const s = g.grade.score, cls = s >= 90 ? "PASS" : s >= 80 ? "FAIL" : "ERROR";
  const p = g.grade.parts || {};
  return el("span", { class: `badge ${cls}`,
    title: `structure ${p.structure}/35 · audit ${p.audit}/25 · voice ${p.voice}/25 · clean ${p.clean}/15\n` +
           (g.grade.issues || []).join("\n") }, s);
}

async function loadGuides() {
  const { guides } = await api("/api/guides");
  state.guides = guides;
  const tb = $("#guides tbody");
  tb.replaceChildren();
  const busy = !!(state.job && state.job.running);
  for (const g of guides) {
    const st = g.status || {};
    tb.append(el("tr", {},
      el("td", {}, el("strong", {}, g.stem)),
      el("td", { class: "num" }, g.questions),
      el("td", {}, g.source ? kb(g.source.bytes) : el("span", { class: "badge missing" }, "missing")),
      el("td", {}, verdictBadge(g)),
      el("td", { class: "num" }, gradeCell(g)),
      el("td", { class: "num" }, st.not_covered ?? ""),
      el("td", {}, fmtTime(st.finished_at || (g.draft && g.draft.modified))),
      el("td", {}, el("div", { class: "row-actions" },
        el("button", { class: "btn small ghost", onclick: () => openViewer(g.stem, g.draft ? "draft" : "guide") }, "Open"),
        el("button", { class: "btn small", disabled: busy || !g.source,
          title: g.source ? "" : "add sources/" + g.stem + ".md first",
          onclick: () => runJob({ mode: "write", guide: g.stem }) }, "Write + audit"),
        el("button", { class: "btn small ghost", disabled: busy, onclick: () => openPipeline(g.stem) }, "Pipeline…"),
        g.filled ? el("a", { class: "btn small ghost", href: `/api/filled?stem=${encodeURIComponent(g.stem)}`,
          title: "Word copy with the answers filled in" }, "Word ⤓") : null,
      )),
    ));
  }
  if (!guides.length) tb.append(el("tr", {}, el("td", { colspan: 8, class: "muted" }, "No guides in guides/")));
  $("#run-all").disabled = busy;
}

async function loadHistory() {
  const { runs } = await api("/api/history");
  const tb = $("#history tbody");
  tb.replaceChildren();
  for (const r of runs.slice(0, 15)) {
    tb.append(el("tr", {},
      el("td", {}, fmtTime(r.finished_at)), el("td", {}, (r.guide || "").replace(/\.md$/, "")),
      el("td", {}, el("span", { class: `badge ${r.verdict}` }, r.verdict)),
      el("td", { class: "num" }, r.grade ?? ""), el("td", {}, r.committed ? "yes" : "no")));
  }
  if (!runs.length) tb.append(el("tr", {}, el("td", { colspan: 5, class: "muted" }, "No runs recorded yet.")));
}

async function loadLogs() {
  const { logs } = await api("/api/logs");
  const ul = $("#logs");
  ul.replaceChildren(...logs.slice(0, 25).map(l => el("li", {},
    el("a", { onclick: () => viewLog(l) }, `${l.dir}/${l.name}`),
    el("span", { class: "muted" }, fmtTime(l.modified)))));
}

async function viewLog(l) {
  const { text } = await api(`/api/log?dir=${encodeURIComponent(l.dir)}&name=${encodeURIComponent(l.name)}`);
  showViewer({ tabs: [], meta: `${l.dir}/${l.name}`, text, editable: false });
}

// ---- OmniRoute ----
let omniCombos = [];
function renderOmni(o, t) {
  if (t && t.dns_name) $("#omni-ui").href = `https://${t.dns_name}:8444/`;
  $("#omni-summary").textContent = !o.up ? "Not running." :
    o.error ? o.error : `Up, ${o.ms} ms. ${o.combos.length} combos. Writer and auditor run through the zdr-* combos; Cline uses whatever is selected on the right.`;
  omniCombos = o.combos || [];
  const tb = $("#combos tbody");
  if (tb.dataset.sig === JSON.stringify(omniCombos)) return;  // keep test results on refresh
  tb.dataset.sig = JSON.stringify(omniCombos);
  tb.replaceChildren(...omniCombos.map(c => {
    const out = el("div", { class: "chain" });
    return el("tr", {},
      el("td", {}, el("strong", {}, c.name), el("div", { class: "chain" }, c.strategy)),
      el("td", {}, el("div", { class: "chain" }, c.models.map((m, i) => [i ? " → " : "", el("b", {}, m)])), out),
      el("td", {}, el("button", { class: "btn small ghost", onclick: (ev) => testCombo(c.name, ev.target, out) }, "Test")));
  }));
  fillModelSelect();
}

async function testCombo(name, btn, out) {
  btn.disabled = true; out.textContent = "testing…";
  try {
    const r = await api("/api/omniroute/test", { method: "POST", body: { model: name } });
    out.textContent = r.ok ? `✓ answered by ${r.served_by} in ${(r.ms / 1000).toFixed(1)} s (finish=${r.finish})`
                           : `✗ ${r.error} (${(r.ms / 1000).toFixed(1)} s)`;
  } catch (e) { out.textContent = "✗ " + e.message; }
  finally { btn.disabled = false; }
}

// ---- Cline ----
let clineState = null;
function fillModelSelect() {
  const sel = $("#cline-model");
  const cur = clineState && clineState.provider && clineState.provider.model;
  const opts = omniCombos.map(c => c.name);
  if (cur && !opts.includes(cur)) opts.push(cur);
  sel.replaceChildren(...opts.map(m => el("option", { value: m, selected: m === cur },
    m + (omniCombos.some(c => c.name === m) ? " (combo, with fallback)" : " (single model)"))));
}

async function loadCline() {
  const c = await api("/api/cline");
  clineState = c;
  if (!c.installed) { $("#cline-summary").textContent = "Cline CLI not installed (npm i -g cline)."; return; }
  const p = c.provider || {};
  $("#cline-summary").textContent = `Cline ${c.version || ""} · provider ${p.id || "?"} → ` +
    (p.via_omniroute ? `OmniRoute (${p.base_url})` : `NOT OmniRoute (${p.base_url || "?"})`) +
    ` · model ${p.model || "?"}`;
  fillModelSelect();
  const issues = [];
  if (!p.via_omniroute) issues.push("Cline is not routed through OmniRoute.");
  for (const sh of c.shadows || [])
    issues.push(`Project-local MCP config ${sh.path} overrides the global one` +
      (sh.servers_with_issues.length ? ` and has broken/mocked: ${sh.servers_with_issues.join(", ")}` : "") +
      ". Remove it (this is how the fabricated Canvas run happened).");
  for (const m of c.mcp || []) for (const i of m.issues || []) issues.push(`${m.source}/${m.name}: ${i}`);
  $("#cline-issues").replaceChildren(issues.length
    ? el("div", {}, issues.map(i => el("div", { class: "issue bad" }, i)))
    : el("div", { class: "issue ok" }, "No mocked MCP servers, no project-local shadow configs, Cline routed through OmniRoute."));
  const byName = {};
  for (const m of c.mcp || []) (byName[m.name] ||= []).push(m);
  $("#mcp tbody").replaceChildren(...Object.entries(byName).map(([name, list]) => el("tr", {},
    el("td", {}, el("strong", {}, name)),
    el("td", {}, list.map(m => m.source).join(" + ")),
    el("td", { class: "chain" }, list[0].command),
    el("td", {}, list.some(m => m.issues.length) ? el("span", { class: "badge ERROR" }, "problem")
      : list.some(m => m.disabled) ? el("span", { class: "badge none" }, "disabled")
      : el("span", { class: "badge PASS" }, "ok")))));
  $("#cline-sessions tbody").replaceChildren(...(c.sessions || []).map(s => el("tr", {},
    el("td", {}, fmtTime(s.started)),
    el("td", {}, el("span", { class: `badge ${s.status === "completed" && !s.exit ? "PASS" : "FAIL"}` }, s.status)),
    el("td", { class: "chain" }, s.model),
    el("td", { class: "prompt" }, s.prompt))));
}

async function saveClineModel() {
  const model = $("#cline-model").value;
  try {
    const r = await api("/api/cline/model", { method: "POST", body: { model } });
    banner(`Cline now uses ${r.new} (was ${r.old}). Takes effect on the next Cline task.`);
    loadCline();
  } catch (e) { alertMsg(e); }
}

async function canvasCheck(btn) {
  btn.disabled = true;
  try {
    const r = await api("/api/canvas/check", { method: "POST", body: {} });
    btn.textContent = r.ok ? `Canvas session OK (${r.ms} ms)` : `Canvas: ${r.error || "HTTP " + r.status}`;
  } catch (e) { btn.textContent = "Canvas check failed"; }
  finally { btn.disabled = false; }
}

// ---- job ----
function setJob(job) {
  const prevRunning = state.job && state.job.running;
  if (job && (!state.job || state.job.id !== job.id)) { state.logOffset = 0; $("#job-log").textContent = ""; }
  if (job) state.job = job;
  else if (state.job) state.job = { ...state.job, running: false };
  const j = state.job;
  $("#job-label").textContent = j ? `${j.label} — ${j.running ? "running since " + fmtTime(j.started)
    : (j.cancelled ? "cancelled" : "finished, exit " + j.returncode)}` : "idle";
  $("#job-cancel").classList.toggle("hidden", !(j && j.running));
  if (prevRunning && !(j && j.running)) refreshAll();
}

async function pollJobLog() {
  if (!state.job) return;
  try {
    const r = await api(`/api/jobs/${state.job.id}/log?offset=${state.logOffset}`);
    if (r.text) {
      const pre = $("#job-log");
      const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
      pre.textContent += r.text;
      if (atBottom) pre.scrollTop = pre.scrollHeight;
    }
    state.logOffset = r.next;
    setJob(r.job);
  } catch (e) { /* transient */ }
}

async function runJob(body) {
  try {
    const { job } = await api("/api/run", { method: "POST", body });
    state.logOffset = 0;
    $("#job-log").textContent = "";
    setJob(job);
    loadGuides();
    $("#job-card").scrollIntoView({ behavior: "smooth" });
  } catch (e) { alertMsg(e); }
}

function alertMsg(e) { banner(String(e.message || e), true); setTimeout(() => loadStatus().catch(() => {}), 8000); }

// ---- viewer ----
const KINDS = [["guide", "Questions"], ["source", "Source"], ["draft", "Draft"], ["audit", "Audit"]];
let viewerCtx = null;

async function openViewer(stem, kind) {
  viewerCtx = { stem, kind };
  const r = await api(`/api/file?kind=${kind}&stem=${encodeURIComponent(stem)}`);
  const editable = kind === "guide" || kind === "source";
  showViewer({
    tabs: KINDS.map(([k, label]) => el("button", { type: "button", class: "tab" + (k === kind ? " active" : ""),
      onclick: () => openViewer(stem, k) }, label)),
    meta: r.exists ? `${stem} · ${kb(r.bytes)} · ${fmtTime(r.modified)}` : `${stem} · (no file yet)`,
    text: r.text, editable,
    note: editable ? "Edits are saved with a backup in backups/dashboard/." :
          kind === "draft" ? "Writer output, verbatim. Not editable here by design." : "",
  });
}

function showViewer({ tabs, meta, text, editable, note }) {
  $("#viewer-tabs").replaceChildren(...tabs);
  $("#viewer-meta").textContent = meta || "";
  const ta = $("#viewer-text");
  ta.value = text || "";
  ta.readOnly = !editable;
  $("#viewer-note").textContent = note || "";
  $("#viewer-save").classList.toggle("hidden", !editable);
  const d = $("#viewer");
  if (!d.open) d.showModal();
}

async function saveViewer() {
  if (!viewerCtx) return;
  const btn = $("#viewer-save");
  btn.disabled = true;
  try {
    await api("/api/file", { method: "PUT", body: { kind: viewerCtx.kind, stem: viewerCtx.stem, text: $("#viewer-text").value } });
    $("#viewer-note").textContent = "Saved.";
    loadGuides();
  } catch (e) { $("#viewer-note").textContent = "Save failed: " + e.message; }
  finally { btn.disabled = false; }
}

// ---- pipeline dialog ----
let pipeGuide = null;
function openPipeline(stem) {
  pipeGuide = stem;
  $("#pipe-guide").textContent = stem;
  $("#pipeline").showModal();
}

// ---- new study guide ----
async function loadCourses() {
  const { courses } = await api("/api/courses");
  const sel = $("#ng-course");
  sel.replaceChildren(...courses.map((c) => el("option", { value: c.name }, `${c.name} (${c.id})`)));
  if (courses.length) loadModules();
  else $("#ng-note").textContent = "Add your courses in pipeline.config.json (Start Here.bat does this).";
}

async function loadModules() {
  const sel = $("#ng-module");
  sel.replaceChildren(el("option", { value: "" }, "loading from Canvas…"));
  try {
    const { modules } = await api(`/api/canvas/modules?course=${encodeURIComponent($("#ng-course").value)}`);
    const have = new Set(state.guides.map((g) => g.stem));
    const opts = modules.filter((m) => m.number !== null).map((m) => {
      const stem = `${$("#ng-course").value}-m${m.number}`;
      return el("option", { value: m.number }, `${m.name}${have.has(stem) ? "  ✓" : ""}`);
    });
    sel.replaceChildren(...(opts.length ? opts : [el("option", { value: "" }, "no numbered modules")]));
  } catch (e) {
    sel.replaceChildren(...Array.from({ length: 20 }, (_, i) => el("option", { value: i + 1 }, `Module ${i + 1}`)));
    $("#ng-note").textContent = "Couldn't read modules from Canvas (" + e.message + "). Pick the number by hand.";
  }
}

const fileB64 = (f) => new Promise((res, rej) => {
  const r = new FileReader();
  r.onload = () => res(String(r.result).split(",")[1]);
  r.onerror = rej;
  r.readAsDataURL(f);
});

async function createGuide() {
  const btn = $("#ng-run");
  const body = { course: $("#ng-course").value, module: $("#ng-module").value, questions: $("#ng-questions").value };
  const f = $("#ng-docx").files[0];
  if (f) { body.docx = await fileB64(f); body.docx_name = f.name; }
  if (document.querySelector("input[name=ng-src]:checked").value === "paste") body.source = $("#ng-source").value;
  btn.disabled = true;
  try {
    const r = await api("/api/guides/new", { method: "POST", body });
    $("#ng-note").textContent = `Working on ${r.stem}. Follow it in the Job panel below.`;
    $("#ng-questions").value = ""; $("#ng-docx").value = ""; $("#ng-source").value = "";
    state.logOffset = 0; $("#job-log").textContent = ""; setJob(r.job); loadGuides();
    $("#job-card").scrollIntoView({ behavior: "smooth" });
  } catch (e) { $("#ng-note").textContent = e.message; }
  finally { btn.disabled = false; }
}

async function openCourseAdd() {
  const box = $("#course-add");
  box.classList.toggle("hidden");
  if (box.classList.contains("hidden")) return;
  const sel = $("#ca-pick");
  sel.replaceChildren(el("option", { value: "" }, "loading from Canvas…"));
  try {
    const { courses } = await api("/api/canvas/courses");
    sel.replaceChildren(...courses.map((c) => el("option", { value: c.id, "data-code": c.code, disabled: c.added },
      `${c.name}${c.added ? " (added)" : ""}`)));
  } catch (e) { sel.replaceChildren(el("option", { value: "" }, e.message)); }
}

async function saveCourse() {
  const sel = $("#ca-pick"), opt = sel.selectedOptions[0];
  if (!opt || !opt.value) return;
  try {
    const r = await api("/api/courses", { method: "POST",
      body: { id: opt.value, code: opt.dataset.code, name: $("#ca-name").value } });
    $("#ng-note").textContent = `Added ${r.name}. Its study guides in Downloads will be recognised by: ${r.match.join(", ") || "(the course code)"}.`;
    $("#course-add").classList.add("hidden");
    await loadCourses();
    $("#ng-course").value = r.name; loadModules();
  } catch (e) { $("#ng-note").textContent = e.message; }
}

// ---- style ----
async function loadStyle() {
  const s = await api("/api/style");
  const box = $("#style-summary");
  if (!s.exists) { box.textContent = "No style learned yet. The default is short, plain answers. Teach it below."; return; }
  const stat = (v, l) => el("div", {}, el("b", {}, v), l);
  box.replaceChildren(
    el("div", { class: "stylegrid" },
      stat(s.words_median, "words per answer"),
      stat(s.sentences_mean, "sentences"),
      stat(`${Math.round(100 * s.fragment_rate)}%`, "fragments"),
      stat(s.contractions_per_100w, "contractions / 100w"),
      stat(s.reading_grade, "reading grade"),
      stat(s.n, "answers learned from")),
    el("div", { class: "muted" }, "Connectors: " + Object.keys(s.connectors_per_100w || {}).slice(0, 6).join(", ") +
      ` · learned ${s.built_at}`),
    el("details", {}, el("summary", {}, "Sentence patterns (topic words blanked)"),
      el("pre", { class: "patterns" }, (s.patterns || []).join("\n"))),
    s.samples_file_present ? el("p", { class: "hint" }, "Note: samples.txt still exists. It's no longer needed and can be removed.") : null,
  );
}

async function learnStyle() {
  const btn = $("#style-run");
  btn.disabled = true;
  try {
    const r = await api("/api/style", { method: "POST", body: { text: $("#style-text").value } });
    $("#style-text").value = "";
    $("#style-note").textContent = r.message || "Learned.";
    loadStyle();
  } catch (e) { $("#style-note").textContent = e.message; }
  finally { btn.disabled = false; }
}

async function loadAgent() {
  const a = await api("/api/agent");
  $("#agent-summary").textContent = `Downloads agent: ${a.watch ? "watching" : "off"} · runner ${a.runner}` +
    (a.running ? " · working now…" : a.report_time ? ` · last report ${fmtTime(a.report_time)}` : "");
  $("#agent-report").textContent = a.report || "No report yet.";
}

function refreshAll() {
  return Promise.allSettled([loadStatus(), loadGuides(), loadHistory(), loadLogs(), loadCline(), loadStyle(), loadAgent()]);
}

document.addEventListener("DOMContentLoaded", async () => {
  $("#refresh").addEventListener("click", refreshAll);
  $("#ng-course").addEventListener("change", loadModules);
  $("#cline-preset").addEventListener("change", (ev) => { if (ev.target.value) $("#cline-prompt").value = ev.target.value; });
  $("#course-add-open").addEventListener("click", openCourseAdd);
  $("#ca-save").addEventListener("click", saveCourse);
  $("#ng-run").addEventListener("click", createGuide);
  $("#inbox-run").addEventListener("click", () => runJob({ mode: "inbox" }));
  $("#style-run").addEventListener("click", learnStyle);
  for (const r of document.querySelectorAll("input[name=ng-src]"))
    r.addEventListener("change", () => $("#ng-source").classList.toggle("hidden",
      document.querySelector("input[name=ng-src]:checked").value !== "paste"));
  $("#run-all").addEventListener("click", () => runJob({ mode: "write" }));
  $("#job-cancel").addEventListener("click", async () => {
    if (state.job) await api(`/api/jobs/${state.job.id}/cancel`, { method: "POST", body: {} }).catch(alertMsg);
  });
  $("#viewer-save").addEventListener("click", saveViewer);
  $("#cline-model-save").addEventListener("click", saveClineModel);
  $("#canvas-check").addEventListener("click", (ev) => canvasCheck(ev.target));
  $("#cookie-refresh").addEventListener("click", () => runJob({ mode: "cookie" }));
  $("#cline-run").addEventListener("click", () => {
    const prompt = $("#cline-prompt").value.trim();
    if (prompt.length < 3) return;
    runJob({ mode: "cline", prompt, plan: $("#cline-plan").checked });
  });
  $("#pipeline").addEventListener("close", () => {
    const d = $("#pipeline");
    if (d.returnValue !== "run") return;
    const stages = {};
    for (const cb of d.querySelectorAll("input[type=checkbox]")) stages[cb.name] = cb.checked;
    runJob({ mode: "pipeline", guide: pipeGuide, stages });
  });
  try {
    const { login } = await api("/api/whoami");
    $("#whoami").textContent = `Signed in through Tailscale as ${login}`;
  } catch (e) { $("#whoami").textContent = e.message; }
  try {
    const { jobs } = await api("/api/jobs");
    if (jobs.length) setJob(jobs[0]);
  } catch {}
  await refreshAll();
  loadCourses().catch((e) => { $("#ng-note").textContent = e.message; });
  setInterval(pollJobLog, 2000);
  setInterval(() => loadStatus().catch(() => {}), 20000);
  setInterval(() => { if (!(state.job && state.job.running)) { loadGuides(); loadHistory(); } }, 30000);
  setInterval(() => loadCline().catch(() => {}), 60000);
  setInterval(() => loadAgent().catch(() => {}), 30000);
});
