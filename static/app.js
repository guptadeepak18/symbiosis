/* Symbiosis SPA — dependency-free. All dynamic text is inserted via textContent (no innerHTML), so AI/student text can't inject markup. */
"use strict";

// ---------- helpers ----------
const $ = (s, r = document) => r.querySelector(s);
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
let toastT;
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("on"), 2600); }
async function api(method, url, body) {
  const form = typeof FormData !== "undefined" && body instanceof FormData;
  const r = await fetch(url, { method, headers: body && !form ? { "Content-Type": "application/json" } : {}, body: body ? (form ? body : JSON.stringify(body)) : undefined, credentials: "same-origin" });
  let data = null; try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) {
    let msg = data && data.detail ? data.detail : r.statusText;
    if (Array.isArray(msg)) msg = msg.map(e => (e.loc || []).slice(1).join(".") + ": " + e.msg).join("; ");
    const err = new Error(msg); err.status = r.status; throw err;
  }
  return data;
}
const GET = u => api("GET", u), POST = (u, b) => api("POST", u, b || {}), PUT = (u, b) => api("PUT", u, b), PATCH = (u, b) => api("PATCH", u, b);
const pct = (a, b) => b ? Math.round(100 * a / b) : 0;
const fmt = n => (n == null ? "–" : Math.round(n * 100) / 100);
const cls = p => p >= 70 ? "good" : p >= 45 ? "mid" : "low";
const bar = p => h("div", { class: "bar " + cls(p) }, h("i", { style: `width:${Math.min(100, Math.max(0, p))}%` }));
const pillFor = s => ({ graded: "ok", ready: "", generating: "warn", grading: "warn", submitted: "warn", failed: "bad", grading_failed: "bad" }[s] || "");

// tiny safe markdown: paragraphs, **bold**, *italic*, `code`, - lists, | tables |
function inline(text) {
  const out = []; const re = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g; let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    out.push(t.startsWith("**") ? h("b", {}, t.slice(2, -2)) : t.startsWith("`") ? h("code", {}, t.slice(1, -1)) : h("i", {}, t.slice(1, -1)));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
function md(src) {
  const root = h("div"); const lines = String(src || "").split("\n"); let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(l)) {
      const rows = []; while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(lines[i].trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim())); i++; }
      const body = rows.filter(r => !r.every(c => /^:?-{2,}:?$/.test(c)));
      const head = body.shift();
      root.append(h("table", {}, h("thead", {}, h("tr", {}, head.map(c => h("th", {}, inline(c))))), h("tbody", {}, body.map(r => h("tr", {}, r.map(c => h("td", {}, inline(c))))))));
      continue;
    }
    if (/^\s*([-*•]|\d+[.)])\s+/.test(l)) {
      const ordered = /^\s*\d/.test(l); const items = [];
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*([-*•]|\d+[.)])\s+/, "")); i++; }
      root.append(h(ordered ? "ol" : "ul", {}, items.map(t => h("li", {}, inline(t))))); continue;
    }
    const para = []; while (i < lines.length && lines[i].trim() && !/^\s*\|/.test(lines[i]) && !/^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) { para.push(lines[i]); i++; }
    root.append(h("p", {}, inline(para.join(" "))));
  }
  return root;
}

// ---------- state / routing ----------
let ME = null, TYPES = [], timers = [];
const EXT = []; // [regex, handler, roles] registered by app2.js
function clearTimers() { timers.forEach(clearInterval); timers = []; }
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter(n => n != null && n !== false));
function setView(...nodes) { const a = $("#app"); a.replaceChildren(...nodes.flat(Infinity).filter(n => n != null && n !== false)); window.scrollTo(0, 0); }
function nav() {
  const n = $("#nav"); n.replaceChildren();
  n.append(h("a", { class: "brand", href: "#/" }, "Symbiosis"));
  if (!ME) return;
  const links = ME.role === "student" ? [["#/", "Dashboard"], ["#/mastery", "My mastery"], ["#/new", "Practice"]]
    : ME.role === "faculty" ? [["#/tests", "Tests"], ["#/faculty", "Attempts"], ["#/insights", "Class insights"], ["#/bank", "Question bank"], ["#/review", "Review"], ["#/quality", "Quality"], ["#/faculty/subjects", "My subjects"]]
    : [["#/tests", "Tests"], ["#/faculty", "Attempts"], ["#/insights", "Class insights"], ["#/bank", "Question bank"], ["#/review", "Review"], ["#/quality", "Quality"], ["#/admin/subjects", "Subjects & syllabus"], ["#/admin/users", "Users"], ["#/admin/ai", "AI provider"]];
  const cur = location.hash || "#/";
  links.forEach(([href, t]) => n.append(h("a", { href, class: cur === href ? "on" : "" }, t)));
  n.append(h("span", { class: "sp" }), h("span", { class: "who" }, `${ME.name} · ${ME.role}${ME.programme ? " · " + ME.programme + " Y" + ME.year : ""}`),
    h("button", { class: "ghost small", onclick: async () => { await POST("/api/auth/logout"); ME = null; location.hash = "#/login"; route(); } }, "Sign out"));
}
async function route() {
  clearTimers();
  if (typeof removeLock === "function") removeLock();
  const hash = location.hash || "#/";
  if (ME && typeof showSkeleton === "function" && hash !== window.__lastHash) showSkeleton();
  window.__lastHash = hash;
  try {
    if (!ME) { try { ME = await GET("/api/auth/me"); } catch { /* not signed in */ } }
    if (!TYPES.length && ME) TYPES = await GET("/api/types");
  } catch (e) { /* ignore */ }
  nav();
  if (!ME) return viewAuth(hash.includes("register") ? "register" : "login");
  for (const [re, fn, roles] of EXT) {
    const m = hash.match(re);
    if (m && roles.includes(ME.role)) { try { return await fn(m); } catch (e) { return setView(h("div", { class: "card err" }, e.message || "Something went wrong")); } }
  }
  const [, a, b, c] = hash.split("/");
  try {
    if (ME.role === "student") {
      if (!a) return await viewDashboard();
      if (a === "new") return await viewNew();
      if (a === "a" && b) return await viewAssessment(+b);
      location.hash = "#/";
    } else {
      if (a === "faculty" && b === "a" && c) return await viewAttemptDetail(+c);
      if (a === "faculty" && b === "subjects") return await viewFacultySubjects();
      if (a === "faculty" || !a) return await viewAttempts();
      if (ME.role === "admin" && a === "admin" && b === "users") return await viewUsers();
      if (ME.role === "admin" && a === "admin" && b === "subjects") return await viewAdminSubjects();
      if (ME.role === "admin" && a === "admin" && b === "ai") return await viewAI();
      location.hash = "#/faculty";
    }
  } catch (e) { setView(h("div", { class: "card err" }, e.message || "Something went wrong")); }
}
window.addEventListener("hashchange", route);

// ---------- auth ----------
function viewAuth(mode) {
  const err = h("div", { class: "err" });
  const f = n => $("#" + n).value.trim();
  const isReg = mode === "register";
  const form = h("div", { class: "card", style: "max-width:420px;margin:40px auto" },
    h("h1", {}, isReg ? "Create student account" : "Sign in"),
    h("p", { class: "sub" }, "AI-generated assessments with critical feedback for MBA / PGDM students."),
    isReg && [h("label", { for: "name" }, "Full name"), h("input", { id: "name", autocomplete: "name" })],
    h("label", { for: "email" }, "Email"), h("input", { id: "email", type: "email", autocomplete: "email" }),
    h("label", { for: "pw" }, "Password" + (isReg ? " (min 8 characters)" : "")), h("input", { id: "pw", type: "password", autocomplete: isReg ? "new-password" : "current-password" }),
    isReg && h("div", { class: "row" },
      h("div", { class: "grow" }, h("label", { for: "prog" }, "Programme"), h("select", { id: "prog" }, h("option", {}, "MBA"), h("option", {}, "PGDM"))),
      h("div", { class: "grow" }, h("label", { for: "year" }, "Year"), h("select", { id: "year" }, h("option", { value: 1 }, "First year"), h("option", { value: 2 }, "Second year")))),
    err,
    h("div", { class: "row", style: "margin-top:14px" },
      h("button", {
        onclick: async (ev) => {
          ev.target.disabled = true; err.textContent = "";
          try {
            ME = isReg ? await POST("/api/auth/register", { name: f("name"), email: f("email"), password: $("#pw").value, programme: $("#prog").value, year: +$("#year").value })
              : await POST("/api/auth/login", { email: f("email"), password: $("#pw").value });
            location.hash = "#/"; route();
          } catch (e) { err.textContent = e.message; ev.target.disabled = false; }
        }
      }, isReg ? "Create account" : "Sign in"),
      h("a", { href: isReg ? "#/login" : "#/register" }, isReg ? "Have an account? Sign in" : "New student? Register")));
  setView(form);
  form.addEventListener("keydown", e => { if (e.key === "Enter") form.querySelector("button").click(); });
}

// ---------- student: dashboard ----------
async function viewDashboard() {
  const [list, tests, mast] = await Promise.all([GET("/api/assessments"), GET("/api/tests"), GET("/api/mastery")]);
  const graded = list.filter(a => a.status === "graded");
  const avg = graded.length ? Math.round(graded.reduce((s, a) => s + pct(a.total, a.max_total), 0) / graded.length) : null;
  setView(
    h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, `Hello, ${ME.name.split(" ")[0]}`), h("p", { class: "sub" }, `${list.length} assessments taken${avg != null ? " · average " + avg + "%" : ""}`)),
      h("button", { class: "ghost", onclick: () => (location.hash = "#/new") }, "Practice assessment")),
    mast.filter(m => m.due_count > 0).map(m => h("div", { class: "card", style: "border-color:var(--brand)" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, `${m.due_count} topic${m.due_count > 1 ? "s" : ""} due for a re-test in ${m.name}`), h("div", { class: "muted small" }, "Short, timed, fresh questions in a different format - this is what turns a pass into mastery.")), h("a", { class: "btn", href: `#/mastery/${m.subject_id}`, style: "text-decoration:none" }, "Open my mastery map")))),
    tests.length ? [h("h2", {}, "Scheduled tests"), tests.map(t => { const [lbl, cl] = stateLabel[t.state] || ["", ""], at = t.attempt;
      return h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, t.title), h("div", { class: "muted small" }, `${t.subject} · ${fdt(t.opens_at)} → ${fdt(t.closes_at)} · ${t.duration_min} min · ${t.total_marks} marks${t.customised ? " · customised for your group" : ""}`)),
        h("span", { class: "pill " + cl }, lbl), at && at.status === "graded" ? h("b", {}, `${fmt(at.total)}/${fmt(at.max_total)} · ${at.band}`) : null,
        h("a", { class: "btn", href: at ? `#/a/${at.id}` : `#/test/${t.id}`, style: "text-decoration:none" }, at ? (at.status === "graded" ? "View result" : "Continue") : t.state === "open" ? "Open test" : "Details"))); }), h("h2", {}, "Practice")] : null,
    list.length ? h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Subject", "Type", "Level", "Status", "Score", ""].map(t => h("th", {}, t)))),
      h("tbody", {}, list.map(a => h("tr", {}, h("td", {}, a.subject), h("td", {}, a.type_name), h("td", {}, a.difficulty),
        h("td", {}, h("span", { class: "pill " + pillFor(a.status) }, a.status.replace("_", " "))),
        h("td", {}, a.status === "graded" ? `${fmt(a.total)}/${fmt(a.max_total)} · ${a.band}` : ""),
        h("td", {}, h("a", { href: `#/a/${a.id}` }, a.status === "ready" ? "Continue" : "Open"))))))) : h("div", { class: "card muted" }, "No assessments yet. Pick a subject and a type to generate your first one."));
}

// ---------- student: new assessment ----------
async function viewNew() {
  const subjects = await GET("/api/subjects");
  if (!subjects.length) return setView(h("div", { class: "card" }, "No subjects are available for your programme/year yet. Ask your admin."));
  const st = { subject: subjects[0], type: null, topics: new Set(), diff: "medium" };
  const root = h("div");
  const err = h("div", { class: "err" });
  function render() {
    const s = st.subject;
    const avail = TYPES.filter(t => t.available && !(s.disabled_types || []).includes(t.key));
    if (!st.type || !avail.find(t => t.key === st.type.key)) st.type = avail[0];
    const typeCard = t => h("div", { class: "tcard" + (st.type.key === t.key ? " sel" : ""), onclick: () => { st.type = t; render(); } }, h("b", {}, t.name), h("span", {}, t.description));
    const group = (title, cat) => { const ts = avail.filter(t => t.category === cat); return ts.length ? [h("h3", {}, title), h("div", { class: "grid" }, ts.map(typeCard))] : []; };
    root.replaceChildren(
      h("h1", {}, "New assessment"), h("p", { class: "sub" }, "Questions are generated from your subject's syllabus. Answer keys stay hidden until you submit."),
      h("div", { class: "card" },
        h("label", {}, "Subject"),
        h("select", { onchange: e => { st.subject = subjects.find(x => x.id == e.target.value); st.topics.clear(); render(); } }, subjects.map(x => h("option", { value: x.id, selected: x.id === s.id }, `${x.code} — ${x.name}`))),
        h("label", {}, "Units to cover " , h("span", { class: "muted small" }, "(none selected = whole syllabus)")),
        s.topics.length ? h("div", {}, s.topics.map(t => h("label", { class: "opt" + (st.topics.has(t.id) ? " sel" : "") },
          h("input", { type: "checkbox", checked: st.topics.has(t.id), onchange: e => { e.target.checked ? st.topics.add(t.id) : st.topics.delete(t.id); render(); } }), h("span", {}, `Unit ${t.unit_no}: ${t.title}`)))) : h("div", { class: "muted small" }, "No structured units; the whole syllabus text will be used.")),
      h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, "Assessment type"), group("Conventional", "conventional"), group("Beyond the usual — tests understanding, not recall", "unconventional")),
      h("div", { class: "card" }, h("div", { class: "row" },
        h("div", { class: "grow" }, h("label", {}, "Difficulty"), h("select", { id: "diff", onchange: e => (st.diff = e.target.value) }, ["easy", "medium", "hard"].map(d => h("option", { value: d, selected: d === st.diff }, d)))),
        h("div", { class: "grow" }, h("label", {}, "Number of questions"), h("input", { id: "count", type: "number", min: 1, max: 15, value: st.type.default_count })),
        h("div", { class: "grow" }, h("label", {}, "Time limit (minutes, optional)"), h("input", { id: "tl", type: "number", min: 1, max: 240, placeholder: "none" }))),
        err, h("div", { style: "margin-top:14px" }, h("button", {
          onclick: async ev => {
            ev.target.disabled = true; err.textContent = "";
            try {
              const a = await POST("/api/assessments", { subject_id: s.id, type_key: st.type.key, difficulty: st.diff, topic_ids: [...st.topics], num_questions: +$("#count").value || null, time_limit_min: +$("#tl").value || null });
              location.hash = `#/a/${a.id}`;
            } catch (e) { err.textContent = e.message; ev.target.disabled = false; }
          }
        }, "Generate assessment"))));
  }
  render(); setView(root);
}

// ---------- student: assessment (generating / take / grading / result) ----------
async function viewAssessment(id) {
  const a = await GET(`/api/assessments/${id}`);
  if (a.status === "defence") return viewDefence(a);
  if (["generating", "grading", "submitted", "defence_prep"].includes(a.status)) {
    const msg = { generating: ["Preparing your questions…", "Questions are being assembled for you (from the faculty question bank and/or written fresh by the AI) and checked. The timer has not started."],
      defence_prep: ["Preparing your follow-up questions…", "Short follow-ups about your own answers are being written. Your written answers are already being marked."],
      grading: ["Grading your answers…", "Each answer is marked against a hidden rubric and you'll get specific feedback. This can take a minute or two."], submitted: ["Grading your answers…", "Each answer is marked against a hidden rubric and you'll get specific feedback."] }[a.status];
    setView(h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, h("span", { class: "spin" }), msg[0]), h("p", { class: "muted" }, msg[1]), h("a", { href: "#/" }, "Back to dashboard (it keeps working)")));
    const t = setInterval(async () => { try { const x = await GET(`/api/assessments/${id}`); if (x.status !== a.status) { clearInterval(t); route(); } } catch { /* retry */ } }, 2500);
    timers.push(t); return;
  }
  if (a.status === "failed") return setView(h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, "Couldn't generate this assessment"), h("div", { class: "err" }, a.error),
    h("button", { onclick: async () => { await POST(`/api/assessments/${id}/retry-generation`); route(); } }, "Try again")));
  if (a.status === "grading_failed") return setView(h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, "Grading hit a problem"), h("div", { class: "err" }, a.error),
    h("p", { class: "muted" }, "Your answers are saved. Retry grading — already-graded questions are kept."), h("button", { onclick: async () => { await POST(`/api/assessments/${id}/regrade`); route(); } }, "Retry grading")));
  if (a.status === "graded") return viewResult(id);
  return viewTake(a);
}

function viewTake(a) {
  const answers = {}; a.questions.forEach(q => (answers[q.id] = { ...q.answer }));
  const tkey = `tele:${a.id}`; let tele = {}; try { tele = JSON.parse(sessionStorage.getItem(tkey) || "{}"); } catch { /* fresh */ }
  a.questions.forEach(q => (tele[q.id] = { ...newTel(), ...(tele[q.id] || {}) }));
  if (a.lock_ui) installLock(a.id);
  let dirty = false, saving = false;
  async function save() { if (!dirty || saving) return; saving = true; dirty = false; try { sessionStorage.setItem(tkey, JSON.stringify(tele)); await PUT(`/api/assessments/${a.id}/answers`, { answers, telemetry: tele }); } catch (e) { dirty = true; if (e.status === 409) toast(e.message); } saving = false; }
  const mark = () => { dirty = true; };
  timers.push(setInterval(save, 4000));

  const wc = t => (String(t || "").match(/\b\w[\w'-]*\b/g) || []).length;
  function textBox(q, key, ph) {
    const lim = q.word_limit; const ctr = h("div", { class: "muted small" });
    const upd = () => { const n = wc(answers[q.id][key]); ctr.textContent = lim ? `${n} / ${lim} words` : `${n} words`; ctr.style.color = lim && n > lim ? "var(--bad)" : ""; };
    const ta = h("textarea", { placeholder: ph || "Type your answer…", oninput: e => { answers[q.id][key] = e.target.value; mark(); upd(); } }); ta.value = answers[q.id][key] || "";
    ta.dataset.qid = q.id; if (a.lock_ui) trackTyping(ta, tele[q.id]);
    upd(); return [ta, ctr];
  }
  function choices(q) {
    const box = h("div");
    const draw = () => box.replaceChildren(...q.options.map(o => h("label", { class: "opt" + (answers[q.id].choice === o.id ? " sel" : "") },
      h("input", { type: "radio", name: "q" + q.id, checked: answers[q.id].choice === o.id, onchange: () => { answers[q.id].choice = o.id; mark(); draw(); } }), h("span", {}, h("b", {}, o.id + ". "), o.text))));
    draw(); return box;
  }
  function confidence(q) {
    const box = h("div", { class: "conf" });
    const draw = () => box.replaceChildren(h("span", { class: "small muted" }, "How sure are you?"), ...[25, 50, 75, 90, 100].map(v => h("label", { class: answers[q.id].confidence === v ? "sel" : "" },
      h("input", { type: "radio", name: "c" + q.id, style: "display:none", onchange: () => { answers[q.id].confidence = v; mark(); draw(); } }), v + "%")));
    draw(); return box;
  }
  function ranking(q) {
    const names = Object.fromEntries(q.items.map(i => [i.id, i.text]));
    const box = h("div");
    const draw = () => {
      const order = answers[q.id].order && answers[q.id].order.length === q.items.length ? answers[q.id].order : q.items.map(i => i.id);
      box.replaceChildren(h("div", { class: "small muted" }, "Order from MOST to LEAST important:"), ...order.map((id, idx) => h("div", { class: "rank" }, h("b", {}, idx + 1), h("span", { class: "grow", style: "flex:1" }, names[id]),
        h("button", { class: "ghost small", disabled: idx === 0, onclick: () => { const o = [...order]; [o[idx - 1], o[idx]] = [o[idx], o[idx - 1]]; answers[q.id].order = o; mark(); draw(); } }, "↑"),
        h("button", { class: "ghost small", disabled: idx === order.length - 1, onclick: () => { const o = [...order]; [o[idx + 1], o[idx]] = [o[idx], o[idx + 1]]; answers[q.id].order = o; mark(); draw(); } }, "↓"))));
      if (!(answers[q.id].order || []).length) { answers[q.id].order = order; mark(); }
    };
    draw(); return [box, h("label", {}, "Justify your ranking"), ...textBox(q, "justification", "Explain the criteria you used and the trade-offs…")];
  }
  function body(q) {
    switch (q.fmt) {
      case "single_choice": return choices(q);
      case "choice_confidence": return [choices(q), confidence(q)];
      case "choice_reason": return [choices(q), h("label", {}, "Why? (1–2 sentences)"), ...textBox(q, "reason", "Explain your reasoning…")];
      case "numeric": return [h("label", {}, "Final answer" + (q.unit ? ` (${q.unit})` : "")), h("input", { value: answers[q.id].value || "", oninput: e => { answers[q.id].value = e.target.value; mark(); } }), h("label", {}, "Working"), ...textBox(q, "working", "Show your steps…")];
      case "ranking": return ranking(q);
      default: return textBox(q, "text");
    }
  }
  const timer = h("div", { class: "timer", style: "display:none" });
  if (a.deadline) {
    const off = new Date(a.server_now).getTime() - Date.now(); const end = new Date(a.deadline).getTime();
    const tick = () => { const ms = end - (Date.now() + off); timer.style.display = ""; timer.classList.toggle("low", ms < 120000); const s = Math.max(0, Math.floor(ms / 1000)); timer.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; if (ms <= 0) { clearInterval(ti); submit(true); } };
    var ti = setInterval(tick, 1000); timers.push(ti); tick();
  }
  const err = h("div", { class: "err" });
  async function submit(auto) {
    let predicted = null;
    if (!auto) { predicted = await askPrediction(); if (predicted === undefined) return; }  // undefined = cancelled
    dirty = true; await save(); dirty = false;
    try { await POST(`/api/assessments/${a.id}/submit`, predicted == null ? {} : { predicted_percent: predicted }); route(); } catch (e) { err.textContent = e.message; }
  }
  const answered = q => { const x = answers[q.id]; return !!(x.choice || (x.text || "").trim() || (x.value || "").trim() || (x.justification || "").trim()); };
  setView(timer, a.lock_ui && h("div", { class: "card", style: "background:var(--warn-bg);border-color:var(--warn-line)" }, h("b", {}, "Test mode: "), "copy, paste and right-click are disabled, and leaving this tab is recorded for your faculty. Type your own answers."), h("h1", {}, a.title || a.type_name), h("p", { class: "sub" }, `${a.subject} · ${a.type_name} · ${a.difficulty}`), a.instructions && h("div", { class: "card" }, a.instructions),
    a.questions.map(q => h("div", { class: "card" }, h("div", { class: "q-head" }, h("span", {}, `Question ${q.position} of ${a.questions.length}${q.topic ? " · " + q.topic : ""}`), h("span", {}, `${q.marks} marks`)),
      q.exhibit && h("div", { class: "exhibit" }, md(q.exhibit)), h("div", { class: "q-prompt" }, q.prompt), (q.pack_refs || []).length ? h("div", { class: "muted small" }, "Based on course material: " + q.pack_refs.join("; ")) : null, body(q))),
    err, h("div", { class: "row" }, h("button", { onclick: () => submit(false) }, "Submit for grading"), h("button", { class: "ghost", onclick: async () => { dirty = true; await save(); toast("Progress saved"); } }, "Save progress"), h("span", { class: "muted small" }, "Answers autosave every few seconds.")));
}

// ---------- results (shared by student + faculty) ----------
function critBlock(g) {
  const d = g.detail || {};
  if (g.auto && d.correct !== undefined) {
    return h("div", {}, d.note ? h("div", { class: "muted" }, d.note) : h("div", { class: d.correct ? "good-l" : "fb" }, d.correct ? "Correct." : `Incorrect — you chose ${d.chosen}, the answer is ${d.correct_option}.`,
      d.confidence != null && ` You were ${d.confidence}% sure.`), d.explanation && h("p", {}, h("b", {}, "Why: "), d.explanation),
      d.chosen && !d.correct && (d.option_feedback || {})[d.chosen] && h("p", {}, h("b", {}, "About your choice: "), d.option_feedback[d.chosen]));
  }
  return h("div", {},
    (d.criteria || []).length ? h("table", {}, h("thead", {}, h("tr", {}, ["Criterion", "Marks", "Evidence & comment"].map(t => h("th", {}, t)))),
      h("tbody", {}, d.criteria.map(c => h("tr", {}, h("td", {}, c.criterion), h("td", { style: "white-space:nowrap" }, `${fmt(c.score)} / ${fmt(c.max)}`),
        h("td", {}, c.evidence && h("div", { class: "quote" }, `“${c.evidence}”`), c.comment))))) : null,
    d.critical_feedback && h("div", { class: "fb" }, h("b", {}, "Critical feedback: "), d.critical_feedback),
    (d.mistakes || []).length ? [h("h3", {}, "What went wrong"), h("ul", {}, d.mistakes.map(m => h("li", {}, m)))] : null,
    (d.strengths || []).length ? [h("h3", {}, "What worked"), h("ul", {}, d.strengths.map(m => h("li", {}, m)))] : null,
    d.how_to_improve && h("div", { class: "good-l" }, h("b", {}, "How to improve: "), d.how_to_improve));
}
function answerView(q) {
  const a = q.answer || {}, r = q.reveal || {};
  if (q.options && q.options.length) {
    return h("div", {}, q.options.map(o => h("div", { class: "opt" + (o.id === r.correct_option ? " right" : o.id === a.choice ? " wrong" : "") + (o.id === a.choice ? " sel" : "") }, h("span", {}, h("b", {}, o.id + ". "), o.text,
      o.id === a.choice ? "  ← your answer" : "", o.id === r.correct_option ? "  ✓ correct" : ""))), a.reason && [h("div", { class: "small muted" }, "Your reasoning:"), h("pre", { class: "ans" }, a.reason)]);
  }
  if (q.fmt === "numeric") return h("pre", { class: "ans" }, `Final answer: ${a.value || "—"}${q.unit ? " " + q.unit : ""}\n\n${a.working || ""}`);
  if (q.fmt === "ranking") { const names = Object.fromEntries((q.items || []).map(i => [i.id, i.text])); return h("div", {}, h("div", { class: "small muted" }, "Your order:"), h("ol", {}, (a.order || []).map(i => h("li", {}, names[i] || i))), h("div", { class: "small muted" }, "Expert order:"), h("ol", {}, (r.correct_order || []).map(i => h("li", {}, names[i] || i))), h("pre", { class: "ans" }, a.justification || "")); }
  return h("pre", { class: "ans" }, a.text || "(no answer)");
}
function resultBody(res, staff) {
  const r = res.report || {}, p = r.percent ?? pct(res.total, res.max_total);
  const out = [h("div", { class: "card" }, h("div", { class: "row" },
    h("div", {}, h("div", { class: "score" }, fmt(res.total), h("small", {}, ` / ${fmt(res.max_total)}`)), h("span", { class: "pill " + cls(p).replace("good", "ok").replace("mid", "warn").replace("low", "bad") }, `${p}% · ${res.band}`)),
    h("div", { class: "grow" }, r.overall_comment && h("p", { style: "margin:0" }, r.overall_comment))),
    (r.priorities || []).length ? [h("h3", {}, "Your top study priorities"), h("ol", {}, r.priorities.map(x => h("li", {}, x)))] : null,
    (r.patterns || []).length ? [h("h3", {}, "Patterns across your answers"), h("ul", {}, r.patterns.map(x => h("li", {}, x)))] : null,
    r.calibration && r.calibration.n ? h("div", { class: "exhibit" }, h("b", {}, "Calibration: "), `average confidence ${r.calibration.mean_confidence}% vs accuracy ${r.calibration.accuracy}%. ${r.calibration.label}`) : null,
    r.defence ? h("div", { class: "exhibit" }, h("b", {}, "Follow-up defence: "), `${fmt(r.defence.score)}/${fmt(r.defence.max)} (${r.defence.percent}%) vs ${r.defence.written_percent_on_probed}% on the same questions in writing. `, r.defence.note) : null,
    res.integrity ? h("div", { class: "exhibit" }, h("b", {}, "Question sources: "), `${(res.composition || {}).bank_questions || 0} from the question bank, ${(res.composition || {}).ai_questions || 0} AI-written` + ((res.composition || {}).verification && (res.composition.verification.generated) ? ` (${res.composition.verification.failed_first_pass} rejected by the verifier, ${res.composition.verification.replaced} replaced)` : "")) : null)];
  if (res.integrity && res.integrity.flags.length) out.splice(1, 0, h("div", { class: "card", style: "border-color:var(--warn-line);background:var(--warn-bg)" }, h("h3", { style: "margin-top:0" }, "Integrity signals — for faculty judgement only"),
    h("ul", {}, res.integrity.flags.map(f => h("li", {}, f))), h("p", { class: "muted small", style: "margin:0" }, "These never change a mark. People draft elsewhere, lose connection or switch tabs innocently; use them as a reason for a short conversation.")));
  if ((r.topics || []).length > 1) out.push(h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "By topic"), r.topics.map(t => h("div", { class: "row", style: "margin:6px 0" }, h("div", { style: "width:42%" }, t.topic), h("div", { class: "grow" }, bar(t.percent)), h("div", { style: "width:90px;text-align:right" }, `${fmt(t.score)}/${fmt(t.max)}`)))));
  res.questions.forEach(q => {
    const g = q.grade;
    out.push(h("div", { class: "card" }, h("div", { class: "q-head" }, h("span", {}, `Question ${q.position}${q.topic ? " · " + q.topic : ""}`), h("span", { class: "pill " + (g ? cls(pct(g.score, g.max)).replace("good", "ok").replace("mid", "warn").replace("low", "bad") : "") }, g ? `${fmt(g.score)} / ${fmt(g.max)}` : "")),
      q.exhibit && h("div", { class: "exhibit" }, md(q.exhibit)), h("div", { class: "q-prompt" }, q.prompt), answerView(q), g && critBlock(g),
      g && g.override_score != null && h("div", { class: "exhibit" }, h("b", {}, "Faculty adjusted the mark"), ` (AI gave ${fmt(g.ai_score)}). `, g.override_comment),
      g && g.flagged && staff && h("div", { class: "pill warn" }, "Low AI confidence — please review"),
      q.reveal && q.reveal.answer_key && h("details", {}, h("summary", { class: "small" }, "Model answer / key points"), h("div", { class: "exhibit" }, md(q.reveal.answer_key), q.reveal.explanation && md(q.reveal.explanation))),
      !staff && typeof appealControl === "function" && h("div", { style: "margin-top:8px" }, appealControl(res, q)),
      !staff && h("div", { style: "margin-top:8px" }, q.reported ? h("span", { class: "muted small" }, "You reported this question.") : h("button", { class: "ghost small", onclick: async e => { const why = prompt("What is wrong with this question? (ambiguous, wrong key, off-syllabus…)"); if (why && why.trim().length > 2) { await POST(`/api/questions/${q.id}/report`, { reason: why.trim() }); e.target.replaceWith(h("span", { class: "muted small" }, "Thanks — reported to faculty.")); } } }, "Report a problem with this question")),
      staff && g && staff(q, g)));
  });
  if (typeof predictionNote === "function") { const pn = predictionNote(res, staff); if (pn) out.splice(1, 0, pn); }
  if (typeof oralNote === "function") { const on = oralNote(res); if (on) out.splice(1, 0, on); }
  if ((res.defence || []).length) out.push(h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, "Follow-up questions (defence of your answers)"),
    res.defence.map(d => h("div", { style: "margin:12px 0;padding-bottom:10px;border-bottom:1px solid var(--line)" }, h("div", { class: "q-head" }, h("span", {}, `Follow-up ${d.position}${d.question_position ? " · on question " + d.question_position : ""}`), h("span", { class: "pill " + (d.score != null ? cls(pct(d.score, d.marks)).replace("good", "ok").replace("mid", "warn").replace("low", "bad") : "") }, d.score != null ? `${fmt(d.score)} / ${fmt(d.marks)}` : "")),
      h("div", { class: "q-prompt" }, d.prompt), h("pre", { class: "ans" }, d.answer || (d.status === "timeout" ? "(time ran out)" : "(no answer)")),
      d.detail && d.detail.critical_feedback ? h("div", { class: "fb" }, h("b", {}, "Feedback: "), d.detail.critical_feedback) : null, d.looks_for ? h("details", {}, h("summary", { class: "small" }, "What a strong answer shows"), h("div", { class: "exhibit" }, d.looks_for)) : null))));
  if (typeof uptakeBlock === "function" && res.uptake) out.push(uptakeBlock(res, staff));
  return out;
}
async function viewResult(id) {
  const res = await GET(`/api/assessments/${id}/result`);
  const appeals = typeof appealsPanel === "function" ? await appealsPanel(res) : null;
  setView(h("a", { href: "#/" }, "← Dashboard"), h("h1", {}, res.title || res.type_name), h("p", { class: "sub" }, `${res.subject} · ${res.type_name} · ${res.difficulty}`), resultBody(res, null), appeals,
    h("div", { class: "row" }, h("button", { onclick: () => (location.hash = "#/new") }, "Take another"), h("button", { class: "ghost", onclick: () => window.print() }, "Print")));
}

// ---------- faculty / admin ----------
async function viewAttempts() {
  const subs = await GET("/api/faculty/subjects"); const root = h("div"); const st = { subject: "", flagged: false };
  async function load() {
    const q = new URLSearchParams(); if (st.subject) q.set("subject_id", st.subject); if (st.flagged) q.set("flagged", "true");
    const rows = await GET("/api/faculty/attempts?" + q);
    $("#tbl").replaceChildren(rows.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Prog.", "Subject", "Type", "Status", "Score", "Flags", ""].map(t => h("th", {}, t)))),
      h("tbody", {}, rows.map(r => h("tr", {}, h("td", {}, r.student), h("td", {}, `${r.programme || ""} Y${r.year || ""}`), h("td", {}, r.subject), h("td", {}, r.type_key), h("td", {}, h("span", { class: "pill " + pillFor(r.status) }, r.status)),
        h("td", {}, r.total != null ? `${fmt(r.total)}/${fmt(r.max_total)} · ${r.band}` : ""), h("td", {}, r.flagged ? h("span", { class: "pill warn" }, r.flagged) : ""), h("td", {}, h("a", { href: `#/faculty/a/${r.id}` }, "Review")))))) : h("div", { class: "muted" }, "No attempts yet."));
  }
  root.append(h("h1", {}, "Student attempts"), h("p", { class: "sub" }, ME.role === "admin" ? "All subjects" : "Subjects you teach"),
    h("div", { class: "row" }, h("select", { style: "max-width:320px", onchange: e => { st.subject = e.target.value; load(); } }, h("option", { value: "" }, "All my subjects"), subs.map(s => h("option", { value: s.id }, s.name))),
      h("label", { class: "row", style: "margin:0" }, h("input", { type: "checkbox", onchange: e => { st.flagged = e.target.checked; load(); } }), "Only needing review (low AI confidence)")),
    h("div", { class: "card", id: "tbl" }));
  setView(root); await load();
}
async function viewAttemptDetail(id) {
  const res = await GET(`/api/faculty/attempts/${id}`);
  const staffBlock = (q, g) => {
    const sc = h("input", { type: "number", step: "0.5", min: 0, max: q.marks, value: g.override_score ?? "", placeholder: `AI: ${fmt(g.ai_score)}`, style: "max-width:120px" });
    const cm = h("input", { value: g.override_comment || "", placeholder: "Comment to the student (optional)" });
    return h("div", { class: "exhibit" }, h("b", {}, "Faculty override"), h("div", { class: "row", style: "margin-top:6px" }, sc, h("span", { class: "muted" }, `/ ${q.marks}`), h("div", { class: "grow" }, cm),
      h("button", { class: "small", onclick: async () => { try { await PUT(`/api/faculty/grades/${g.id}/override`, { score: sc.value === "" ? null : +sc.value, comment: cm.value }); toast("Saved"); route(); } catch (e) { toast(e.message); } } }, "Save")));
  };
  const s = res.student || {};
  setView(h("a", { href: "#/faculty" }, "← Attempts"), h("h1", {}, `${s.name} · ${res.subject}`), h("p", { class: "sub" }, `${s.programme} Year ${s.year} · ${res.type_name} · ${res.difficulty} · ${res.status}`),
    h("div", { class: "row" }, h("a", { class: "btn", href: `/api/faculty/attempts/${id}/export.html`, style: "text-decoration:none" }, "Download this attempt (HTML → PDF)"), res.schedule_title && h("span", { class: "muted" }, "Test: " + res.schedule_title)),
    res.status === "graded" ? resultBody(res, staffBlock) : h("div", { class: "card" }, "Not graded yet: " + res.status + (res.error ? " — " + res.error : "")),
    h("div", { class: "row" }, h("button", { class: "ghost", onclick: async () => { await POST(`/api/faculty/attempts/${id}/regrade`, { force: false }); toast("Re-grading missing questions…"); } }, "Retry missing grades"),
      h("button", { class: "danger", onclick: async () => { if (confirm("Re-grade EVERY question with the AI? Faculty overrides will be discarded.")) { await POST(`/api/faculty/attempts/${id}/regrade`, { force: true }); toast("Re-grading…"); setTimeout(route, 1500); } } }, "Re-grade everything with AI")));
}
async function viewFacultySubjects() {
  const subs = await GET("/api/faculty/subjects");
  setView(h("h1", {}, "My subjects"), h("p", { class: "sub" }, "AI guidance is added to every assessment prompt for the subject: emphasise frameworks, local context, exam style…"),
    subs.length ? subs.map(s => { const ta = h("textarea", { placeholder: "e.g. Prefer Indian FMCG and D2C examples. Use Kotler's 4Ps and STP terminology. Keep numerical problems in INR." }); ta.value = s.faculty_guidance || ""; const an = h("div", { class: "muted small" }, "Loading analytics…");
      GET(`/api/faculty/subjects/${s.id}/analytics`).then(a => an.replaceChildren(a.attempts ? [h("div", {}, `${a.attempts} graded attempts · average ${a.average_percent}%`),
        a.by_topic.length ? h("div", {}, h("b", {}, "Weakest topics: "), a.by_topic.slice(0, 3).map(t => `${t.topic} (${t.percent}%)`).join("; ")) : null,
        a.hardest_questions.length ? h("div", {}, h("b", {}, "Hardest question: "), `${a.hardest_questions[0].prompt} (${a.hardest_questions[0].percent}%)`) : null,
        a.question_reports.length ? h("div", { class: "err" }, `${a.question_reports.length} question(s) reported by students: ` + a.question_reports.slice(0, 3).map(r => r.reason).join(" | ")) : null] : "No graded attempts yet.")).catch(() => {});
      return h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, `${s.code} — ${s.name}`), h("div", { class: "small muted" }, `${s.topics.length} syllabus units`), an, h("details", { style: "margin:10px 0" }, h("summary", {}, h("b", {}, "Syllabus / curriculum")), syllabusCard(s, true)), h("label", {}, "AI guidance for this subject"), ta,
        h("div", { style: "margin-top:8px" }, h("button", { onclick: async () => { await PUT(`/api/subjects/${s.id}/guidance`, { faculty_guidance: ta.value }); toast("Guidance saved"); } }, "Save guidance"))); }) : h("div", { class: "card muted" }, "No subjects assigned to you yet."));
}
async function viewUsers() {
  const users = await GET("/api/admin/users"); const err = h("div", { class: "err" });
  const f = id => $("#" + id).value.trim();
  setView(h("h1", {}, "Users"), h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Add faculty / admin / student"),
    h("div", { class: "grid" }, h("div", {}, h("label", {}, "Name"), h("input", { id: "un" })), h("div", {}, h("label", {}, "Email"), h("input", { id: "ue", type: "email" })),
      h("div", {}, h("label", {}, "Temporary password (min 8)"), h("input", { id: "up", type: "text" })),
      h("div", {}, h("label", {}, "Role"), h("select", { id: "ur" }, ["faculty", "admin", "student"].map(r => h("option", {}, r))))), err,
    h("div", { style: "margin-top:12px" }, h("button", { onclick: async () => { err.textContent = ""; try { await POST("/api/admin/users", { name: f("un"), email: f("ue"), password: f("up"), role: f("ur") }); toast("User created"); route(); } catch (e) { err.textContent = e.message; } } }, "Create user"))),
    h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Name", "Email", "Role", "Programme", "Active", ""].map(t => h("th", {}, t)))),
      h("tbody", {}, users.map(u => h("tr", {}, h("td", {}, u.name), h("td", {}, u.email), h("td", {}, u.role), h("td", {}, u.programme ? `${u.programme} Y${u.year}` : ""), h("td", {}, u.active ? "yes" : "no"),
        h("td", {}, h("button", { class: "ghost small", onclick: async () => { try { await PATCH(`/api/admin/users/${u.id}`, { active: !u.active }); route(); } catch (e) { toast(e.message); } } }, u.active ? "Deactivate" : "Activate"), " ",
          h("button", { class: "ghost small", onclick: async () => { const p = prompt("New password (min 8 characters)"); if (p) { try { await PATCH(`/api/admin/users/${u.id}`, { password: p }); toast("Password reset"); } catch (e) { toast(e.message); } } } }, "Reset password"))))))));
}
async function viewAdminSubjects() {
  const [subs, faculty] = await Promise.all([GET("/api/subjects"), GET("/api/admin/users?role=faculty")]);
  const root = h("div"); let cur = null;
  function list() {
    root.replaceChildren(h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, "Subjects & syllabus")), h("button", { onclick: () => edit({ topics: [], disabled_types: [], faculty: [], active: true }) }, "Add subject")),
      subs.length ? h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Code", "Name", "Programme / year", "Units", "Faculty", ""].map(t => h("th", {}, t)))),
        h("tbody", {}, subs.map(s => h("tr", {}, h("td", {}, s.code), h("td", {}, s.name), h("td", {}, `${s.programme || "MBA+PGDM"} · ${s.year ? "Y" + s.year : "Y1+Y2"}`), h("td", {}, s.topics.length), h("td", {}, s.faculty.map(f => f.name).join(", ")), h("td", {}, h("button", { class: "ghost small", onclick: () => edit(s) }, "Edit"))))))) : h("div", { class: "card muted" }, "No subjects yet."));
  }
  function edit(s) {
    cur = JSON.parse(JSON.stringify(s)); const err = h("div", { class: "err" });
    const val = id => $("#" + id).value;
    const typeBoxes = TYPES.filter(t => t.available).map(t => h("label", { class: "opt" }, h("input", { type: "checkbox", checked: !(cur.disabled_types || []).includes(t.key), onchange: e => { cur.disabled_types = (cur.disabled_types || []).filter(k => k !== t.key); if (!e.target.checked) cur.disabled_types.push(t.key); } }), h("span", {}, t.name)));
    root.replaceChildren(h("a", { href: "#/admin/subjects", onclick: e => { e.preventDefault(); route(); } }, "← All subjects"), h("h1", {}, cur.id ? `Edit ${cur.name}` : "New subject"),
      h("div", { class: "card" }, h("div", { class: "grid" }, h("div", {}, h("label", {}, "Code"), h("input", { id: "sc", value: cur.code || "" })), h("div", { style: "grid-column:span 2" }, h("label", {}, "Name"), h("input", { id: "sn", value: cur.name || "" })),
        h("div", {}, h("label", {}, "Programme"), h("select", { id: "sp" }, [["", "Both"], ["MBA", "MBA"], ["PGDM", "PGDM"]].map(([v, t]) => h("option", { value: v, selected: (cur.programme || "") === v }, t)))),
        h("div", {}, h("label", {}, "Year"), h("select", { id: "sy" }, [["", "Both"], ["1", "First year"], ["2", "Second year"]].map(([v, t]) => h("option", { value: v, selected: String(cur.year || "") === v }, t)))),
        h("div", {}, h("label", {}, "Active"), h("select", { id: "sa" }, h("option", { value: "1", selected: cur.active }, "Yes"), h("option", { value: "0", selected: !cur.active }, "No")))),
        h("label", {}, "Description"), h("input", { id: "sd", value: cur.description || "" }),
        h("h3", {}, "Enabled assessment types"), h("div", { class: "grid" }, typeBoxes)),
      cur.id && syllabusCard(cur),
      cur.id && h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, "Faculty"), h("div", { id: "fl" }, cur.faculty.map(f => h("span", { class: "pill", style: "margin-right:6px" }, f.name, " ", h("a", { href: "#", onclick: async e => { e.preventDefault(); await api("DELETE", `/api/subjects/${cur.id}/faculty/${f.id}`); cur.faculty = cur.faculty.filter(x => x.id !== f.id); edit(cur); } }, "✕")))),
        h("div", { class: "row", style: "margin-top:8px" }, h("select", { id: "fsel", style: "max-width:300px" }, faculty.map(f => h("option", { value: f.id }, f.name))), h("button", { class: "ghost", onclick: async () => { if (!faculty.length) return toast("Create a faculty user first"); const id = +val("fsel"); await POST(`/api/subjects/${cur.id}/faculty`, { faculty_id: id }); const f = faculty.find(x => x.id === id); if (!cur.faculty.find(x => x.id === id)) cur.faculty.push({ id, name: f.name }); edit(cur); } }, "Assign"))),
      err, h("button", { onclick: async () => { err.textContent = ""; const body = { code: val("sc"), name: val("sn"), programme: val("sp") || null, year: val("sy") ? +val("sy") : null, description: val("sd"), active: val("sa") === "1", disabled_types: cur.disabled_types || [] };
        try { const saved = cur.id ? await PUT(`/api/subjects/${cur.id}`, body) : await POST("/api/subjects", body); toast("Subject saved"); const i = subs.findIndex(x => x.id === saved.id); i >= 0 ? (subs[i] = saved) : subs.push(saved); edit(saved); } catch (e) { err.textContent = e.message; } } }, "Save subject details"));
  }
  list(); setView(root);
}
async function viewAI() {
  const st = await GET("/api/admin/ai-status"); const out = h("div", { class: "muted small" });
  setView(h("h1", {}, "AI provider"), st.model_policy.floor_enforced === false ? h("div", { class: "banner warn" }, h("b", {}, "Model quality floor is switched off. "), "The AI models in use may be weaker than Claude Sonnet. Marks and questions can be less accurate, so faculty should review results before relying on them. Run the Grader validation in Quality before trusting AI marks.") : "", h("div", { class: "card" }, h("p", {}, h("b", {}, "Active: "), st.provider.provider, st.fallback ? ` (fallback: ${st.fallback})` : ""), h("pre", { class: "ans" }, JSON.stringify(st.provider, null, 2)),
    h("p", {}, h("b", {}, "Models: "), Object.entries(st.models).map(([k, v]) => `${k}=${v || "(provider default)"}`).join(" · ")),
    h("p", { class: "muted small" }, "Switch provider (cli / anthropic / openai / fake) by editing AI_PROVIDER in .env and restarting the server."),
    h("button", { onclick: async ev => { ev.target.disabled = true; out.textContent = "Calling the model…"; const r = await POST("/api/admin/ai-test"); out.textContent = r.ok ? `OK via ${r.provider} (${r.model}) in ${r.seconds}s` : "FAILED: " + r.error; out.style.color = r.ok ? "var(--ok)" : "var(--bad)"; ev.target.disabled = false; } }, "Test the connection"), out),
    h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Usage so far"), st.usage.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Provider", "Calls", "Input tokens", "Output tokens", "Notional cost (USD)"].map(t => h("th", {}, t)))), h("tbody", {}, st.usage.map(u => h("tr", {}, h("td", {}, u.provider), h("td", {}, u.calls), h("td", {}, u.input_tokens), h("td", {}, u.output_tokens), h("td", {}, u.notional_cost_usd))))) : "No AI calls yet."));
}

window.addEventListener("DOMContentLoaded", route);
