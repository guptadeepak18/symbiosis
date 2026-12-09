/* Symbiosis — part 2: scheduled tests, locked test-taking helpers, defence round, faculty schedules / question bank / groups. */
"use strict";

const fdt = iso => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "–");
const dtLocal = iso => { const d = new Date(iso); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
const toIso = v => new Date(v).toISOString();
const stateLabel = { upcoming: ["Upcoming", "warn"], open: ["Open now", "ok"], in_progress: ["In progress", "warn"], completed: ["Completed", "ok"], closed: ["Closed", "bad"], cancelled: ["Cancelled", "bad"] };

// ---------- locked test mode: no copy / cut / paste / right-click; every attempt is logged (flag-only signal for faculty) ----------
const LockState = { q: [], aid: null, timer: null, cleanup: null };
function logEvent(kind, value, qid) { LockState.q.push({ kind, value: value || 0, qid: qid || undefined }); if (LockState.q.length >= 20) flushEvents(); }
function flushEvents(keepalive) {
  if (!LockState.aid || !LockState.q.length) return;
  const events = LockState.q.splice(0, 60);
  fetch(`/api/assessments/${LockState.aid}/events`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ events }), keepalive: !!keepalive, credentials: "same-origin" }).catch(() => {});
}
function installLock(aid) {
  removeLock(); LockState.aid = aid; document.body.classList.add("locked");
  const activeQ = () => { const el = document.activeElement; return el && el.dataset && el.dataset.qid ? +el.dataset.qid : undefined; };
  const stop = kind => e => { e.preventDefault(); e.stopPropagation(); logEvent(kind, 0, activeQ()); toast("Copy, paste and right-click are disabled during tests."); };
  const L = [["copy", stop("copy_blocked")], ["cut", stop("copy_blocked")], ["paste", stop("paste_blocked")], ["contextmenu", stop("contextmenu_blocked")],
    ["dragstart", e => e.preventDefault()], ["drop", stop("paste_blocked")], ["dragover", e => e.preventDefault()],
    ["beforeinput", e => { if (/^insertFrom(Paste|Drop|Yank)|^insertReplacementText/.test(e.inputType || "")) stop("paste_blocked")(e); }],
    ["keydown", e => {
      const k = (e.key || "").toLowerCase(), mod = e.ctrlKey || e.metaKey, inField = /^(textarea|input)$/i.test((document.activeElement || {}).tagName || "");
      if ((mod && ["c", "v", "x", "p", "s", "u"].includes(k)) || (mod && k === "a" && !inField) || (mod && e.shiftKey && ["i", "j", "c"].includes(k)) || k === "f12" || (e.shiftKey && k === "insert") || (mod && k === "insert")) stop("key_blocked")(e);
    }]];
  L.forEach(([n, f]) => document.addEventListener(n, f, true));
  let hiddenAt = 0;
  const vis = () => { if (document.hidden) { hiddenAt = Date.now(); logEvent("hidden"); } else if (hiddenAt) { logEvent("visible", Date.now() - hiddenAt); hiddenAt = 0; flushEvents(); } };
  document.addEventListener("visibilitychange", vis);
  const leave = () => flushEvents(true); window.addEventListener("pagehide", leave);
  LockState.timer = setInterval(() => flushEvents(), 8000);
  LockState.cleanup = () => { L.forEach(([n, f]) => document.removeEventListener(n, f, true)); document.removeEventListener("visibilitychange", vis); window.removeEventListener("pagehide", leave); };
}
function removeLock() {
  flushEvents(true); clearInterval(LockState.timer);
  if (LockState.cleanup) LockState.cleanup();
  LockState.cleanup = null; LockState.aid = null; document.body.classList.remove("locked");
}
// typing telemetry for one textarea: how much was typed here vs arrived otherwise (flag-only)
function trackTyping(ta, tel) {
  let last = 0;
  ta.addEventListener("keydown", () => { const n = Date.now(); if (last && n - last < 5000) tel.active_ms += n - last; last = n; tel.keys++; });
  ta.addEventListener("beforeinput", e => { const len = (e.data || "").length || 1; if (/^insertText|^insertCompositionText|^insertLineBreak/.test(e.inputType || "")) tel.typed += len; tel.max_insert = Math.max(tel.max_insert, len); });
  ta.addEventListener("input", e => { if (/^insertFrom|^insertReplacement/.test(e.inputType || "")) tel.paste_attempts++; });
}
const newTel = () => ({ typed: 0, max_insert: 0, paste_attempts: 0, active_ms: 0, keys: 0 });

// ---------- student: a scheduled test ----------
async function viewTestPage(id) {
  const t = await GET(`/api/tests/${id}`); let chosen = t.types[0] && t.types[0].key; const err = h("div", { class: "err" });
  const codeIn = h("input", { placeholder: "6-digit access code", inputmode: "numeric", maxlength: 6, style: "max-width:200px" });
  const [lbl, cl] = stateLabel[t.state] || ["", ""];
  const typeCards = h("div", { class: "grid" });
  const draw = () => typeCards.replaceChildren(...t.types.map(x => h("div", { class: "tcard" + (chosen === x.key ? " sel" : ""), onclick: () => { chosen = x.key; draw(); } }, h("b", {}, x.name), h("span", {}, x.description))));
  draw();
  setView(h("a", { href: "#/" }, "← Dashboard"), h("h1", {}, t.title), h("p", { class: "sub" }, `${t.subject_code} · ${t.subject}`),
    h("div", { class: "card" }, h("div", { class: "row" }, h("span", { class: "pill " + cl }, lbl), t.customised && h("span", { class: "pill" }, "customised for your group")),
      h("table", {}, h("tbody", {}, [["Opens", fdt(t.opens_at)], ["Last time to start", fdt(t.closes_at)], ["Time allowed", `${t.duration_min} minutes (starts when your questions appear)`], ["Total marks", t.total_marks],
        ["Difficulty", t.difficulty], ["Session", t.supervised ? "Supervised - in the exam room; your invigilator will give you an access code" : "Unsupervised"], ["Follow-up questions", t.defence ? `Yes — ${t.defence_items} short, timed follow-ups on your own answers (${t.defence_weight_pct}% of the marks)` : "No"]].map(([a, b]) => h("tr", {}, h("th", { style: "width:200px" }, a), h("td", {}, b))))),
      t.instructions && h("div", { class: "exhibit" }, t.instructions)),
    h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Rules for this test"), h("ul", {}, h("li", {}, "The timer runs once your questions appear and cannot be paused."), h("li", {}, "Copy, paste and right-click are disabled. Type your own answers."),
      h("li", {}, "Leaving this tab or window is recorded and shown to your faculty."), h("li", {}, "After you submit you answer a few short follow-up questions about your own answers, also timed."), h("li", {}, "You get one attempt. Your result and feedback appear as soon as grading finishes."))),
    t.attempt ? h("div", { class: "card" }, `You started this test: status ${t.attempt.status.replace("_", " ")}. `, h("a", { href: `#/a/${t.attempt.id}` }, t.attempt.status === "graded" ? "View result" : "Continue"))
      : t.state === "open" ? h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Choose how you want to be assessed"), typeCards, t.supervised ? h("div", { style: "margin-top:10px" }, h("label", {}, "Access code from your invigilator"), codeIn) : null, err,
        h("div", { style: "margin-top:14px" }, h("button", { onclick: async ev => { if (!confirm(`Start now? You'll have ${t.duration_min} minutes and only one attempt.`)) return; ev.target.disabled = true; try { const r = await POST(`/api/tests/${id}/start`, { type_key: chosen, access_code: codeIn.value }); location.hash = `#/a/${r.assessment_id}`; } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, "Start test")))
        : h("div", { class: "card muted" }, t.state === "upcoming" ? "This test hasn't opened yet." : "This test is no longer available."));
}

// ---------- student: defence round ----------
async function viewDefence(a) {
  if (a.lock_ui) installLock(a.id);
  const root = h("div"); setView(root);
  const tel = newTel(); let cur = null, tick = null, sending = false;
  async function load() {
    const d = await GET(`/api/assessments/${a.id}/defence`);
    clearInterval(tick);
    if (!d.current) { removeLock(); return route(); }
    cur = d.current; let left = cur.seconds_left; const err = h("div", { class: "err" });
    const ta = h("textarea", { "data-qid": a.questions && a.questions[0] ? a.questions[0].id : "", placeholder: "Answer in your own words (2–4 sentences)…" });
    trackTyping(ta, tel);
    const clock = h("div", { class: "timer", style: "position:static;float:none;display:inline-block" });
    const send = async () => {
      if (sending) return; sending = true; clearInterval(tick);
      try { await POST(`/api/assessments/${a.id}/defence/answer`, { item_id: cur.id, text: ta.value }); } catch (e) { err.textContent = e.message; }
      sending = false; load();
    };
    const upd = () => { clock.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`; clock.classList.toggle("low", left <= 15); if (left <= 0) send(); };
    tick = setInterval(() => { left--; upd(); }, 1000); timers.push(tick); upd();
    fill(root, h("h1", {}, "Follow-up questions"), h("p", { class: "sub" }, `Question ${cur.position} of ${d.total} · ${cur.marks} marks. You can't go back. When the clock hits zero your answer is submitted.`),
      h("div", { class: "card" }, h("div", { class: "q-head" }, h("span", {}, "About your answer to: " + cur.about), clock), h("div", { class: "q-prompt", style: "font-size:16px;margin:14px 0" }, cur.prompt), ta, err,
        h("div", { style: "margin-top:10px" }, h("button", { onclick: send }, d.total === cur.position ? "Submit final answer" : "Submit and continue"))));
    ta.focus();
  }
  await load();
}

// ---------- faculty / admin: tests ----------
async function viewSchedules() {
  const list = await GET("/api/schedules");
  setView(h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, "Scheduled tests"), h("p", { class: "sub" }, "Release a timed test, choose marks, time and difficulty, and customise for groups.")),
    h("button", { onclick: () => (location.hash = "#/tests/new") }, "Schedule a test")),
    list.length ? list.map(s => h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, s.title), h("div", { class: "muted small" }, `${s.subject} · opens ${fdt(s.opens_at)} · closes ${fdt(s.closes_at)} · ${s.duration_min} min · ${s.total_marks} marks · ${s.difficulty}`)),
      h("span", { class: "pill " + (s.status === "published" ? "ok" : s.status === "cancelled" ? "bad" : "warn") }, s.status),
      h("div", { class: "small" }, `${s.graded}/${s.started} graded · ${s.eligible} eligible`), h("a", { href: `#/tests/${s.id}` }, "Open"), h("a", { href: `#/tests/${s.id}/edit` }, "Edit")))) : h("div", { class: "card muted" }, "No tests scheduled yet."));
}

async function viewScheduleForm(id) {
  const subjects = await GET("/api/subjects"); const ex = id ? (await GET("/api/schedules")).find(s => s.id === id) : null;
  if (!subjects.length) return setView(h("div", { class: "card" }, "You aren't assigned to any subject yet."));
  const now = new Date(); now.setMinutes(0, 0, 0); const later = new Date(now.getTime() + 7 * 864e5);
  const st = ex ? { ...ex, opens: dtLocal(ex.opens_at), closes: dtLocal(ex.closes_at) } : { subject_id: subjects[0].id, title: "", instructions: "", opens: dtLocal(now.toISOString()), closes: dtLocal(later.toISOString()), duration_min: 30, total_marks: 20, difficulty: "medium", num_questions: "", allowed_types: [], topic_ids: [], defence_weight_pct: 20, defence_items: 2, defence_seconds: 90, audience_group_ids: [], overrides: [], supervised: false, status: "draft" };
  st.overrides = (st.overrides || []).map(o => ({ ...o, opens_at: o.opens_at ? dtLocal(o.opens_at) : "", closes_at: o.closes_at ? dtLocal(o.closes_at) : "" }));
  let groups = []; const root = h("div"); const err = h("div", { class: "err" });
  async function render() {
    const subj = subjects.find(s => s.id === +st.subject_id); groups = await GET(`/api/groups?subject_id=${subj.id}`);
    const avail = TYPES.filter(t => t.available && !(subj.disabled_types || []).includes(t.key));
    const num = (k, o = {}) => h("input", { type: "number", value: st[k] ?? "", ...o, oninput: e => (st[k] = e.target.value === "" ? "" : +e.target.value) });
    const chk = (arr, v, label) => h("label", { class: "opt" + (arr.includes(v) ? " sel" : "") }, h("input", { type: "checkbox", checked: arr.includes(v), onchange: e => { const i = arr.indexOf(v); e.target.checked ? i < 0 && arr.push(v) : i >= 0 && arr.splice(i, 1); render(); } }), h("span", {}, label));
    const ovRows = h("div");
    st.overrides.forEach((o, i) => ovRows.append(h("div", { class: "card", style: "margin:6px 0;padding:10px" }, h("div", { class: "grid" },
      h("div", {}, h("label", {}, "Group"), h("select", { onchange: e => (o.group_id = +e.target.value) }, groups.map(g => h("option", { value: g.id, selected: g.id === o.group_id }, g.name)))),
      h("div", {}, h("label", {}, "Duration (min)"), h("input", { type: "number", value: o.duration_min ?? "", placeholder: "same", oninput: e => (o.duration_min = e.target.value ? +e.target.value : undefined) })),
      h("div", {}, h("label", {}, "Total marks"), h("input", { type: "number", value: o.total_marks ?? "", placeholder: "same", oninput: e => (o.total_marks = e.target.value ? +e.target.value : undefined) })),
      h("div", {}, h("label", {}, "Difficulty"), h("select", { onchange: e => (o.difficulty = e.target.value || undefined) }, [["", "same"], ["easy", "easy"], ["medium", "medium"], ["hard", "hard"]].map(([v, t]) => h("option", { value: v, selected: (o.difficulty || "") === v }, t)))),
      h("div", {}, h("label", {}, "Questions"), h("input", { type: "number", value: o.num_questions ?? "", placeholder: "same", oninput: e => (o.num_questions = e.target.value ? +e.target.value : undefined) })),
      h("div", {}, h("label", {}, "Opens (optional)"), h("input", { type: "datetime-local", value: o.opens_at || "", oninput: e => (o.opens_at = e.target.value) })),
      h("div", {}, h("label", {}, "Closes (optional)"), h("input", { type: "datetime-local", value: o.closes_at || "", oninput: e => (o.closes_at = e.target.value) }))),
      h("button", { class: "danger small", style: "margin-top:8px", onclick: () => { st.overrides.splice(i, 1); render(); } }, "Remove override"))));
    const body = () => ({
      subject_id: subj.id, title: st.title, instructions: st.instructions || "", opens_at: toIso(st.opens), closes_at: toIso(st.closes), duration_min: +st.duration_min, total_marks: +st.total_marks, difficulty: st.difficulty,
      num_questions: st.num_questions === "" || st.num_questions == null ? null : +st.num_questions, allowed_types: st.allowed_types, topic_ids: st.topic_ids, defence_weight_pct: +st.defence_weight_pct,
      defence_items: +st.defence_items, defence_seconds: +st.defence_seconds, audience_group_ids: st.audience_group_ids, supervised: !!st.supervised,
      overrides: st.overrides.map(o => ({ group_id: o.group_id, duration_min: o.duration_min ?? null, total_marks: o.total_marks ?? null, difficulty: o.difficulty ?? null, num_questions: o.num_questions ?? null, opens_at: o.opens_at ? toIso(o.opens_at) : null, closes_at: o.closes_at ? toIso(o.closes_at) : null })),
    });
    const save = async publish => { err.textContent = ""; try { const s = ex ? await PUT(`/api/schedules/${id}`, body()) : await POST("/api/schedules", body()); if (publish) await POST(`/api/schedules/${s.id}/publish`); toast(publish ? "Published to students" : "Saved"); location.hash = `#/tests/${s.id}`; } catch (e) { err.textContent = e.message; } };
    fill(root, h("a", { href: "#/tests" }, "← Tests"), h("h1", {}, ex ? "Edit test" : "Schedule a test"),
      h("div", { class: "card" }, h("div", { class: "grid" },
        h("div", {}, h("label", {}, "Subject"), h("select", { disabled: !!ex, onchange: e => { st.subject_id = +e.target.value; st.allowed_types = []; st.topic_ids = []; st.audience_group_ids = []; st.overrides = []; render(); } }, subjects.map(s => h("option", { value: s.id, selected: s.id === +st.subject_id }, `${s.code} — ${s.name}`)))),
        h("div", { style: "grid-column:span 2" }, h("label", {}, "Title"), h("input", { value: st.title, oninput: e => (st.title = e.target.value) }))),
        h("label", {}, "Instructions for students (optional)"), h("textarea", { style: "min-height:60px", oninput: e => (st.instructions = e.target.value) }, st.instructions || ""),
        h("div", { class: "grid" }, h("div", {}, h("label", {}, "Opens"), h("input", { type: "datetime-local", value: st.opens, oninput: e => (st.opens = e.target.value) })),
          h("div", {}, h("label", {}, "Last time to start"), h("input", { type: "datetime-local", value: st.closes, oninput: e => (st.closes = e.target.value) })),
          h("div", {}, h("label", {}, "Time allowed (minutes)"), num("duration_min", { min: 5, max: 480 })), h("div", {}, h("label", {}, "Total marks"), num("total_marks", { min: 1, max: 500 })),
          h("div", {}, h("label", {}, "Difficulty"), h("select", { onchange: e => (st.difficulty = e.target.value) }, ["easy", "medium", "hard"].map(d => h("option", { value: d, selected: d === st.difficulty }, d)))),
          h("div", {}, h("label", {}, "Questions (blank = method default)"), num("num_questions", { min: 1, max: 30 })))),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Assessment methods students can choose from"), h("div", { class: "grid" }, avail.map(t => chk(st.allowed_types, t.key, h("span", {}, h("b", {}, t.name), h("br"), h("span", { class: "muted small" }, t.category))))),
        h("h3", {}, "Units covered ", h("span", { class: "muted small" }, "(none = whole syllabus)")), h("div", { class: "grid" }, subj.topics.map(t => chk(st.topic_ids, t.id, `Unit ${t.unit_no}: ${t.title}`)))),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Answer-then-defend follow-ups"), h("p", { class: "muted small" }, "After submitting, the student answers short timed follow-ups aimed at their own answers. This is what makes a pasted answer show up."),
        h("div", { class: "grid" }, h("div", {}, h("label", {}, "Share of total marks (%)"), num("defence_weight_pct", { min: 0, max: 40 })), h("div", {}, h("label", {}, "Number of follow-ups"), num("defence_items", { min: 0, max: 4 })), h("div", {}, h("label", {}, "Seconds per follow-up"), num("defence_seconds", { min: 30, max: 300 })))),
      h("div", { class: "card" }, h("label", { class: "opt" + (st.supervised ? " sel" : "") }, h("input", { type: "checkbox", checked: !!st.supervised, onchange: e => { st.supervised = e.target.checked; render(); } }), h("span", {}, h("b", {}, "Supervised anchor session"), h("br"), h("span", { class: "muted small" }, "Run in an invigilated room. Students need an access code you give out; results are compared with their unsupervised work to spot large gaps."))),
        st.supervised && st.access_code ? h("p", {}, "Access code: ", h("b", { style: "font-size:20px;letter-spacing:3px" }, st.access_code)) : st.supervised ? h("p", { class: "muted small" }, "The access code is generated when you save, and shown on the test page.") : null),
      h("div", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "margin:0;flex:1" }, "Who takes this test"), h("a", { href: `#/groups/${subj.id}` }, "Manage student groups")),
        groups.length ? [h("p", { class: "muted small" }, "Leave all unticked for every eligible student of the subject."), h("div", { class: "grid" }, groups.map(g => chk(st.audience_group_ids, g.id, `${g.name} (${g.members.length})`))),
          h("h3", {}, "Customise for a group"), h("p", { class: "muted small" }, "Different time, marks, difficulty, question count or window for a group (e.g. extra time). Blank fields keep the main setting."), ovRows,
          h("button", { class: "ghost small", onclick: () => { st.overrides.push({ group_id: groups[0].id }); render(); } }, "Add group override")] : h("p", { class: "muted" }, "No groups yet for this subject.")),
      err, h("div", { class: "row" }, h("button", { onclick: () => save(true) }, ex && ex.status === "published" ? "Save changes" : "Save & publish to students"), h("button", { class: "ghost", onclick: () => save(false) }, "Save as draft")));
  }
  await render(); setView(root);
}

async function viewScheduleDetail(id) {
  const p = await GET(`/api/schedules/${id}/progress`); const s = p.schedule;
  const counts = { not_started: 0 }; p.rows.forEach(r => (counts[r.status] = (counts[r.status] || 0) + 1));
  setView(h("a", { href: "#/tests" }, "← Tests"), h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, s.title), h("p", { class: "sub" }, `${s.subject} · opens ${fdt(s.opens_at)} · closes ${fdt(s.closes_at)} · ${s.duration_min} min · ${s.total_marks} marks`)),
    s.supervised ? h("span", { class: "pill warn" }, "Supervised") : null, h("span", { class: "pill " + (s.status === "published" ? "ok" : "warn") }, s.status), h("a", { href: `#/tests/${id}/edit` }, "Edit"),
    s.status !== "cancelled" && h("button", { class: "danger small", onclick: async () => { if (confirm("Cancel this test? Students who haven't started won't be able to.")) { await POST(`/api/schedules/${id}/cancel`); route(); } } }, "Cancel test")),
    s.supervised ? h("div", { class: "card", style: "border-color:var(--warn-line)" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, "Access code for the room: "), h("span", { style: "font-size:26px;letter-spacing:4px;font-weight:700" }, s.access_code), h("div", { class: "muted small" }, "Give it out only once students are seated; regenerate it to lock out anyone who has seen it.")),
      h("button", { class: "ghost small", onclick: async () => { await POST(`/api/schedules/${id}/code`); route(); } }, "New code"))) : null,
    h("div", { class: "card" }, h("div", { class: "row" }, h("b", {}, "Download results:"), h("a", { class: "btn", href: `/api/schedules/${id}/export.csv` }, "CSV (marks & status)"), h("a", { class: "btn", href: `/api/schedules/${id}/export.html`, style: "background:transparent;color:var(--brand)" }, "Full report (HTML → print to PDF)"),
      h("a", { class: "btn", href: `/api/schedules/${id}/export.json`, style: "background:transparent;color:var(--brand)" }, "Everything (JSON)")),
      h("p", { class: "muted small", style: "margin:8px 0 0" }, `${p.rows.length} eligible/participating students · ${counts.not_started} not started · ${p.rows.filter(r => r.status === "graded").length} graded`)),
    h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Group", "Status", "Method", "Time", "Marks", "Band", "Signals", ""].map(t => h("th", {}, t)))),
      h("tbody", {}, p.rows.map(r => h("tr", {}, h("td", {}, r.name, h("div", { class: "muted small" }, `${r.programme || ""} Y${r.year || ""}`)), h("td", {}, r.groups.join(", ")),
        h("td", {}, h("span", { class: "pill " + pillFor(r.status === "not_started" ? "" : r.status) }, r.status.replace("_", " "))), h("td", {}, (TYPES.find(t => t.key === r.type_key) || {}).name || ""), h("td", {}, r.minutes_taken != null ? r.minutes_taken + " min" : ""),
        h("td", {}, r.total != null ? `${fmt(r.total)}/${fmt(r.max_total)}` : ""), h("td", {}, r.band), h("td", {}, (r.integrity_flags.length || r.flagged) ? h("span", { class: "pill warn", title: r.integrity_flags.join("\n") }, `${r.integrity_flags.length + (r.flagged ? 1 : 0)}`) : ""),
        h("td", {}, r.attempt_id ? h("a", { href: `#/faculty/a/${r.attempt_id}` }, "Review") : "")))))));
}

// ---------- faculty: groups ----------
async function viewGroups(sid) {
  const root = h("div"); let q = "";
  async function render() {
    const [groups, studs] = await Promise.all([GET(`/api/groups?subject_id=${sid}`), GET(`/api/students?subject_id=${sid}&q=${encodeURIComponent(q)}`)]);
    const newName = h("input", { placeholder: "New group name (e.g. Extra time, Section B)" });
    fill(root, h("a", { href: "#/tests" }, "← Tests"), h("h1", {}, "Student groups"), h("p", { class: "sub" }, "Groups let you target a test or give some students different settings."),
      h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, newName), h("button", { onclick: async () => { if (newName.value.trim()) { await POST("/api/groups", { subject_id: sid, name: newName.value.trim(), student_ids: [] }); render(); } } }, "Create group"))),
      h("div", { class: "row" }, h("input", { style: "max-width:300px", placeholder: "Filter students by name / email", value: q, onchange: e => { q = e.target.value; render(); } })),
      groups.map(g => { const ids = new Set(g.members.map(m => m.id));
        return h("div", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "margin:0;flex:1" }, `${g.name} (${g.members.length})`), h("button", { class: "danger small", onclick: async () => { try { await api("DELETE", `/api/groups/${g.id}`); render(); } catch (e) { toast(e.message); } } }, "Delete")),
          h("div", { class: "grid", style: "margin-top:8px" }, studs.map(u => h("label", { class: "opt" + (ids.has(u.id) ? " sel" : "") }, h("input", { type: "checkbox", checked: ids.has(u.id), onchange: async e => { e.target.checked ? ids.add(u.id) : ids.delete(u.id); await PUT(`/api/groups/${g.id}`, { name: g.name, student_ids: [...ids] }); render(); } }), h("span", {}, u.name, h("span", { class: "muted small" }, ` ${u.programme} Y${u.year}`))))));
      }));
  }
  await render(); setView(root);
}

// ---------- faculty: question bank + bank/AI mix ----------
const STARTERS = {
  single_choice: { prompt: "", exhibit: "", topic: "", marks: 1, options: [{ id: "A", text: "" }, { id: "B", text: "" }, { id: "C", text: "" }, { id: "D", text: "" }], correct_option: "A", answer_key: "", explanation: "", option_feedback: {} },
  text: { prompt: "", exhibit: "", topic: "", marks: 10, word_limit: 200, answer_key: "Key points: ...", rubric: [{ criterion: "Accuracy", max_marks: 5, descriptor: "" }, { criterion: "Analysis", max_marks: 5, descriptor: "" }], explanation: "" },
};
async function viewBank(sid) {
  const subjects = await GET("/api/subjects"); if (!subjects.length) return setView(h("div", { class: "card" }, "No subjects assigned."));
  sid = sid || subjects[0].id; const subj = subjects.find(s => s.id === sid) || subjects[0]; sid = subj.id;
  const root = h("div"); let tf = "", sf = "", poll = null; const isAdmin = ME.role === "admin";
  async function render() {
    const [pol, items, jobs, bp] = await Promise.all([GET(`/api/subjects/${sid}/policies`), GET(`/api/bank?subject_id=${sid}${tf ? "&type_key=" + tf : ""}${sf ? "&status=" + sf : ""}`), GET(`/api/bank/jobs?subject_id=${sid}`), GET(`/api/subjects/${sid}/blueprint`)]);
    outcomes = bp.outcomes.filter(o => o.status === "approved");
    const gout = h("select", {}, h("option", { value: "" }, "Any outcome"), outcomes.map(o => h("option", { value: o.id }, `${o.code} [${o.bloom}] ${o.text.slice(0, 50)}`)));
    clearInterval(poll); if (jobs.some(j => j.status === "running")) { poll = setInterval(render, 3000); timers.push(poll); }
    const gtype = h("select", {}, TYPES.filter(t => t.available).map(t => h("option", { value: t.key }, t.name))), gdiff = h("select", {}, ["easy", "medium", "hard"].map(d => h("option", { value: d, selected: d === "medium" }, d))), gcount = h("input", { type: "number", min: 1, max: 10, value: 5 });
    const err = h("div", { class: "err" });
    fill(root, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, "Question bank"), h("p", { class: "sub" }, "AI drafts questions (checked by an independent verifier); you edit and approve them; tests draw from approved items per the mix below.")),
      h("select", { style: "max-width:320px", onchange: e => { location.hash = `#/bank/${e.target.value}`; } }, subjects.map(s => h("option", { value: s.id, selected: s.id === sid }, `${s.code} — ${s.name}`)))),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Bank vs AI-generated mix, per assessment type"), h("p", { class: "muted small" }, "Percentage of each student's questions taken from the approved bank; the rest is generated fresh. If the bank has too few unseen items, AI fills the gap." + (isAdmin ? " As admin you can override the faculty value." : "")),
        h("table", {}, h("thead", {}, h("tr", {}, ["Type", "Approved items", "Bank % (faculty)", isAdmin ? "Admin override" : "Admin override", "Effective"].map(t => h("th", {}, t)))),
          h("tbody", {}, pol.map(p => h("tr", {}, h("td", {}, p.name), h("td", {}, p.approved_items), h("td", {}, h("input", { type: "number", min: 0, max: 100, style: "width:80px", value: p.faculty_bank_pct, onchange: async e => { await PUT(`/api/subjects/${sid}/policies/${p.type_key}`, { bank_pct: +e.target.value }); toast("Saved"); render(); } }), " %"),
            h("td", {}, isAdmin ? [h("input", { type: "number", min: 0, max: 100, style: "width:80px", value: p.admin_bank_pct ?? "", placeholder: "none", onchange: async e => { await PUT(`/api/subjects/${sid}/policies/${p.type_key}`, e.target.value === "" ? { clear_admin: true } : { admin_bank_pct: +e.target.value }); render(); } }), " %"] : (p.admin_bank_pct != null ? p.admin_bank_pct + " % (set by admin)" : "–")),
            h("td", {}, h("b", {}, p.effective_pct + "% bank / " + (100 - p.effective_pct) + "% AI"))))))),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Generate draft questions with AI"), h("div", { class: "grid" }, h("div", {}, h("label", {}, "Type"), gtype), h("div", {}, h("label", {}, "Difficulty"), gdiff), h("div", {}, h("label", {}, "How many (1–10)"), gcount), h("div", { style: "grid-column:span 2" }, h("label", {}, "Learning outcome (blueprint)"), gout)), err,
        h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: async ev => { ev.target.disabled = true; try { await POST("/api/bank/generate", { subject_id: sid, type_key: gtype.value, difficulty: gdiff.value, count: +gcount.value, outcome_id: gout.value ? +gout.value : null }); toast("Generating… drafts will appear below"); render(); } catch (e) { err.textContent = e.message; } ev.target.disabled = false; } }, "Generate drafts"),
          h("button", { class: "ghost", onclick: () => editItem(null) }, "Write a question manually")),
        jobs.length ? h("div", { class: "muted small", style: "margin-top:8px" }, jobs.slice(0, 3).map(j => h("div", {}, `${j.type_key} ×${j.requested}: `, h("b", {}, j.status), j.status === "running" ? " …" : ` (${j.created} created)`, j.message ? " — " + j.message : ""))) : null),
      h("div", { class: "row" }, h("select", { style: "max-width:240px", onchange: e => { tf = e.target.value; render(); } }, h("option", { value: "" }, "All types"), TYPES.filter(t => t.available).map(t => h("option", { value: t.key, selected: tf === t.key }, t.name))),
        h("select", { style: "max-width:180px", onchange: e => { sf = e.target.value; render(); } }, [["", "All statuses"], ["draft", "Drafts"], ["approved", "Approved"], ["review", "In review (flagged)"], ["retired", "Retired"]].map(([v, t]) => h("option", { value: v, selected: sf === v }, t)))),
      items.length ? items.map(i => itemCard(i)) : h("div", { class: "card muted" }, "No questions yet. Generate drafts or write one manually."));
  }
  let outcomes = [];
  function itemCard(i) {
    const p = i.payload, v = i.verification || {};
    const vp = v.skipped ? h("span", { class: "pill" }, "not verified") : v.ok === false ? h("span", { class: "pill bad", title: (v.issues || []).join("\n") }, "verifier flagged") : v.ok ? h("span", { class: "pill ok" }, "verified") : h("span", { class: "pill" }, "unverified");
    return h("div", { class: "card" }, h("div", { class: "row" }, h("span", { class: "pill" }, i.type_name), h("span", { class: "pill" }, i.difficulty), h("span", { class: "pill " + (i.status === "approved" ? "ok" : i.status === "retired" || i.status === "review" ? "bad" : "warn") }, i.status), vp, p.formula && h("span", { class: "pill" }, "unique numbers per student"),
      h("span", { class: "muted small" }, `${i.source} · used ${i.times_used}×${i.avg_percent != null ? " · avg " + i.avg_percent + "%" : ""}${i.reports ? " · " + i.reports + " reports" : ""}`)),
      p.exhibit && h("div", { class: "exhibit" }, md(p.exhibit)), h("div", { class: "q-prompt" }, p.prompt),
      (i.flags || []).length ? h("div", { class: "exhibit", style: "border-color:var(--bad)" }, h("b", {}, "Item analysis: "), i.flags.join(" · ")) : null, (p.pack_refs || []).length ? h("div", { class: "muted small" }, "Course pack: " + p.pack_refs.join("; ")) : null,
      h("div", { class: "row small" }, h("span", { class: "muted" }, "Blueprint:"), (() => { const so = h("select", { style: "max-width:260px" }, h("option", { value: "" }, "no outcome"), outcomes.map(o => h("option", { value: o.id, selected: o.id === i.outcome_id }, `${o.code} ${o.text.slice(0, 40)}`))), sb = h("select", { style: "max-width:130px" }, h("option", { value: "" }, "no level"), BLOOM_LEVELS.map(l => h("option", { value: l, selected: l === i.bloom }, l)));
        return [so, sb, h("button", { class: "ghost small", onclick: async () => { await PUT(`/api/bank/${i.id}/tag`, { outcome_id: so.value ? +so.value : null, bloom: sb.value }); toast("Tagged"); render(); } }, "Save tag")]; })()),
      (p.options || []).length ? h("div", {}, p.options.map(o => h("div", { class: "small" }, `${o.id}. ${o.text}${o.id === p.correct_option ? "  ✓" : ""}`))) : null,
      h("details", {}, h("summary", { class: "small" }, "Key, rubric & verifier notes"), h("pre", { class: "ans" }, `${p.answer_key || ""}${p.formula ? "\n\nformula: " + p.formula + "  params: " + JSON.stringify(p.params) : ""}\n\nRubric: ${(p.rubric || []).map(r => `${r.criterion} (${r.max_marks})`).join("; ")}\n\nVerifier: ${(v.issues || []).join(" | ") || "no issues recorded"}`)),
      h("div", { class: "row", style: "margin-top:8px" }, i.status !== "approved" && h("button", { class: "small", onclick: async () => { await POST(`/api/bank/${i.id}/approve`); render(); } }, "Approve"), i.status !== "retired" && h("button", { class: "ghost small", onclick: async () => { await POST(`/api/bank/${i.id}/retire`); render(); } }, "Retire"),
        h("button", { class: "ghost small", onclick: () => editItem(i) }, "Edit"), h("button", { class: "danger small", onclick: async () => { try { await api("DELETE", `/api/bank/${i.id}`); render(); } catch (e) { toast(e.message); } } }, "Delete")));
  }
  function editItem(i) {
    const typeSel = h("select", { disabled: !!i }, TYPES.filter(t => t.available).map(t => h("option", { value: t.key, selected: i && i.type_key === t.key }, t.name)));
    const diff = h("select", {}, ["easy", "medium", "hard"].map(d => h("option", { value: d, selected: (i ? i.difficulty : "medium") === d }, d)));
    const start = i ? i.payload : (STARTERS.text); const ta = h("textarea", { style: "min-height:320px;font:13px/1.4 monospace" }); ta.value = JSON.stringify(start, null, 2); const err = h("div", { class: "err" });
    typeSel.onchange = () => { const f = (TYPES.find(t => t.key === typeSel.value) || {}).fmt; if (!i) ta.value = JSON.stringify(["single_choice", "choice_confidence", "choice_reason"].includes(f) ? STARTERS.single_choice : STARTERS.text, null, 2); };
    const dlg = h("div", { class: "card", style: "border-color:var(--brand)" }, h("h3", { style: "margin-top:0" }, i ? "Edit question (needs re-approval after saving)" : "New question"), h("div", { class: "grid" }, h("div", {}, h("label", {}, "Type"), typeSel), h("div", {}, h("label", {}, "Difficulty"), diff)),
      h("label", {}, "Question JSON ", h("span", { class: "muted small" }, "(prompt, exhibit, options, correct_option, answer_key, rubric…; numerical items can use params + formula with {placeholders})")), ta, err,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: async () => { err.textContent = ""; let payload; try { payload = JSON.parse(ta.value); } catch (e) { return (err.textContent = "Not valid JSON: " + e.message); }
        try { i ? await PUT(`/api/bank/${i.id}`, { payload, difficulty: diff.value }) : await POST("/api/bank", { subject_id: sid, type_key: typeSel.value, difficulty: diff.value, payload }); toast("Saved"); render(); } catch (e) { err.textContent = e.message; } } }, "Save"), h("button", { class: "ghost", onclick: () => render() }, "Cancel")));
    root.prepend(dlg); window.scrollTo(0, 0);
  }
  await render(); setView(root);
}

// ---------- route table ----------
EXT.push(
  [/^#\/test\/(\d+)$/, m => viewTestPage(+m[1]), ["student"]],
  [/^#\/tests$/, () => viewSchedules(), ["faculty", "admin"]],
  [/^#\/tests\/new$/, () => viewScheduleForm(null), ["faculty", "admin"]],
  [/^#\/tests\/(\d+)\/edit$/, m => viewScheduleForm(+m[1]), ["faculty", "admin"]],
  [/^#\/tests\/(\d+)$/, m => viewScheduleDetail(+m[1]), ["faculty", "admin"]],
  [/^#\/groups\/(\d+)$/, m => viewGroups(+m[1]), ["faculty", "admin"]],
  [/^#\/bank(?:\/(\d+))?$/, m => viewBank(m[1] ? +m[1] : null), ["faculty", "admin"]],
);
