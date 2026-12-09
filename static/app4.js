/* Symbiosis — part 4 (Phase C): faculty review queue (oral checks, appeals, anchor gaps), quality (blueprint, course pack, grader validation, item analysis), student appeals. */
"use strict";

const BLOOM_LEVELS = ["remember", "understand", "apply", "analyze", "evaluate", "create"];
const textTypes = () => TYPES.filter(t => t.available);

async function pickSubject(sid, route) {
  const subjects = await GET("/api/subjects");
  if (!subjects.length) return null;
  const subj = subjects.find(s => s.id === sid) || subjects[0];
  const sel = h("select", { style: "max-width:320px", onchange: e => { location.hash = `#/${route}/${e.target.value}`; } }, subjects.map(s => h("option", { value: s.id, selected: s.id === subj.id }, `${s.code} - ${s.name}`)));
  return { subj, sel };
}

// ---------- student: appeals + oral note on the result page ----------
function oralNote(res) {
  if (!res.oral) return null;
  const o = res.oral, txt = o.outcome === "adjusted" ? `Your faculty held a short oral check and adjusted your total from ${fmt(o.from)} to ${fmt(o.to)}.` : o.outcome === "confirmed" ? "Your faculty held a short oral check and confirmed your result." : "Your faculty held a short oral check on this attempt.";
  return h("div", { class: "exhibit" }, h("b", {}, "Oral check: "), txt);
}

function appealControl(res, q) {
  const box = h("span");
  const open = () => {
    const ta = h("textarea", { style: "min-height:70px", placeholder: "Explain what you think was marked wrongly - quote your answer and the part of the question it answers." }), err = h("div", { class: "err" });
    box.replaceChildren(h("div", { class: "exhibit" }, h("b", {}, "Appeal this mark"), ta, err, h("div", { class: "row", style: "margin-top:6px" },
      h("button", { class: "small", onclick: async ev => { ev.target.disabled = true; try { await POST(`/api/assessments/${res.id}/appeals`, { question_id: q.id, reason: ta.value }); box.replaceChildren(h("span", { class: "pill warn" }, "Appeal sent to your faculty")); } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, "Send appeal"),
      h("button", { class: "ghost small", onclick: () => box.replaceChildren(btn) }, "Cancel"))));
  };
  const btn = h("button", { class: "ghost small", onclick: open }, "Appeal this mark");
  box.append(btn);
  return box;
}

async function appealsPanel(res) {
  const mine = (await GET("/api/appeals")).filter(a => a.assessment_id === res.id);
  if (!mine.length) return null;
  return h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Your appeals"), mine.map(a => h("div", { class: "theme" },
    h("div", { class: "row" }, h("b", { class: "grow" }, a.question_position ? `Question ${a.question_position}` : "Whole result"), h("span", { class: "pill " + (a.status === "upheld" ? "ok" : a.status === "partial" ? "warn" : a.status === "rejected" ? "bad" : "") }, a.status)),
    h("div", { class: "muted small" }, a.reason), a.status !== "open" ? h("div", { class: "exhibit" }, h("b", {}, "Faculty response: "), a.response, a.new_score != null ? ` (mark changed from ${fmt(a.old_score)} to ${fmt(a.new_score)})` : "") : null)));
}

// ---------- faculty: review queue ----------
async function viewReview(sid) {
  const p = await pickSubject(sid, "review"); if (!p) return setView(h("div", { class: "card" }, "No subjects assigned."));
  const { subj, sel } = p; const root = h("div");
  async function render() {
    const [oral, appeals, anchor] = await Promise.all([GET(`/api/oral?subject_id=${subj.id}&status=pending`), GET(`/api/appeals?subject_id=${subj.id}&status=open`), GET(`/api/anchor/${subj.id}`)]);
    const oralCard = o => {
      const out = h("select", {}, [["confirmed", "Result confirmed"], ["adjusted", "Adjust the total"], ["concern", "Concern - needs follow-up"]].map(([v, t]) => h("option", { value: v }, t)));
      const pctIn = h("input", { type: "number", min: 0, max: 100, step: 0.5, placeholder: "new %", style: "max-width:100px;display:none" }), notes = h("input", { placeholder: "What the student could / couldn't explain" }), err = h("div", { class: "err" });
      out.onchange = () => (pctIn.style.display = out.value === "adjusted" ? "" : "none");
      return h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, o.student.name), h("div", { class: "muted small" }, `${o.title} · ${o.percent != null ? Math.round(o.percent) + "%" : ""}`)), h("a", { href: `#/faculty/a/${o.assessment_id}` }, "Open attempt")),
        h("ul", {}, o.reasons.map(r => h("li", {}, r))), h("div", { class: "row" }, out, pctIn, h("div", { class: "grow" }, notes),
          h("button", { class: "small", onclick: async ev => { ev.target.disabled = true; try { await POST(`/api/oral/${o.id}/complete`, { outcome: out.value, notes: notes.value, adjusted_percent: out.value === "adjusted" ? +pctIn.value : null }); toast("Recorded"); render(); } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, "Record viva")), err);
    };
    const appealCard = a => {
      const box = h("div");
      const open = async () => {
        const d = await GET(`/api/appeals/${a.id}`), au = d.audit, g = au && au.grade;
        const sc = h("input", { type: "number", step: 0.5, min: 0, max: d.marks || 100, placeholder: "corrected mark", style: "max-width:130px" }), resp = h("input", { placeholder: "Response to the student (required)" }), err = h("div", { class: "err" });
        const decide = (dec) => async ev => { ev.target.disabled = true; try { await POST(`/api/appeals/${a.id}/decide`, { decision: dec, response: resp.value, new_score: sc.value === "" ? null : +sc.value }); toast("Decision sent"); render(); } catch (e) { err.textContent = e.message; ev.target.disabled = false; } };
        fill(box, au ? [h("div", { class: "q-prompt" }, au.prompt), h("pre", { class: "ans" }, au.answer.text || JSON.stringify(au.answer)), h("details", {}, h("summary", { class: "small" }, "Answer key & rubric"), h("pre", { class: "ans" }, au.answer_key + "\n\n" + (au.rubric || []).map(r => `${r.criterion} (${r.max_marks}): ${r.descriptor || ""}`).join("\n"))),
          g ? h("div", { class: "exhibit" }, h("b", {}, "Grading audit: "), `${fmt(g.override_score ?? g.score)}/${fmt(g.max)} · model ${g.model || g.provider} · prompt ${g.prompt_version} · confidence ${g.confidence}` + (g.detail.dual ? ` · markers ${fmt(g.detail.dual.marker_a)} / ${fmt(g.detail.dual.marker_b)}${g.detail.dual.adjudicated ? " (adjudicated)" : ""}` : ""),
            h("div", {}, g.detail.critical_feedback || ""), h("details", {}, h("summary", { class: "small" }, "Raw model output"), h("pre", { class: "ans" }, g.raw_response || ""))) : null] : null,
          h("div", { class: "row" }, sc, h("div", { class: "grow" }, resp), h("button", { class: "small", onclick: decide("upheld") }, "Uphold"), h("button", { class: "ghost small", onclick: decide("partial") }, "Partly"), h("button", { class: "danger small", onclick: decide("rejected") }, "Reject")), err);
      };
      return h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, a.student.name), h("div", { class: "muted small" }, `${a.title} · ${a.question_position ? "Question " + a.question_position : "whole result"}${a.old_score != null ? " · current mark " + fmt(a.old_score) + "/" + fmt(a.marks) : ""}`)), h("button", { class: "ghost small", onclick: open }, "Review & decide")),
        h("div", { class: "exhibit" }, a.reason), box);
    };
    fill(root, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, "Review queue"), h("p", { class: "sub" }, "Human decisions that matter: oral checks, appeals and supervised-anchor gaps.")), sel),
      h("h2", {}, `Oral checks (${oral.length})`), h("p", { class: "muted small" }, "Flagged attempts plus a random sample of Verified results. A short live viva settles them; an adjustment overrides the total and the student is told."),
      oral.length ? oral.map(oralCard) : h("div", { class: "card muted" }, "Nothing waiting."),
      h("h2", {}, `Appeals (${appeals.length})`), appeals.length ? appeals.map(appealCard) : h("div", { class: "card muted" }, "No open appeals."),
      h("h2", {}, "Supervised anchor vs unsupervised results"), h("p", { class: "muted small" }, `Compares each student's invigilated sessions with their unsupervised Verified tests and re-tests. A gap of ${anchor.threshold_pp}+ points (with 2+ unsupervised results) is flagged - a prompt for a conversation, not a verdict.`),
      anchor.rows.length ? h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Supervised", "Unsupervised", "Gap", ""].map(t => h("th", {}, t)))), h("tbody", {}, anchor.rows.map(r => h("tr", {}, h("td", {}, r.name), h("td", {}, `${Math.round(r.anchor_pct)}% (${r.n_anchor})`), h("td", {}, r.unsupervised_pct == null ? "-" : `${Math.round(r.unsupervised_pct)}% (${r.n_unsupervised})`),
        h("td", {}, r.gap == null ? "-" : h("span", { class: "pill " + (r.flag ? "bad" : "") }, (r.gap > 0 ? "+" : "") + r.gap)), h("td", {}, r.flag && r.latest_unsupervised_id ? h("button", { class: "ghost small", onclick: async () => { await POST("/api/oral", { assessment_id: r.latest_unsupervised_id, reason: `Anchor gap: unsupervised ${Math.round(r.unsupervised_pct)}% vs supervised ${Math.round(r.anchor_pct)}%` }); toast("Added to the oral queue"); render(); } }, "Add to oral queue") : "")))))) : h("div", { class: "card muted" }, "No supervised sessions yet. Tick \"Supervised session\" when scheduling a test and run it in a room with the access code."));
  }
  await render(); setView(root);
}

// ---------- faculty: quality ----------
async function viewQuality(sid, tab) {
  const p = await pickSubject(sid, "quality"); if (!p) return setView(h("div", { class: "card" }, "No subjects assigned."));
  const { subj, sel } = p; sid = subj.id; tab = tab || "blueprint"; const root = h("div"); const isAdmin = ME.role === "admin";
  const tabs = [["blueprint", "Blueprint"], ["pack", "Course pack"], ["gold", "Grader validation"], ["items", "Item analysis"]];
  const head = () => [h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, "Quality & trust"), h("p", { class: "sub" }, "Is the content on-syllabus, is the grader fair, are the questions any good?")), sel),
    h("div", { class: "tabs" }, tabs.map(([k, t]) => h("a", { class: k === tab ? "on" : "", href: `#/quality/${sid}/${k}` }, t)))];

  async function blueprint() {
    const b = await GET(`/api/subjects/${sid}/blueprint`), cov = b.coverage; const err = h("div", { class: "err" });
    const text = h("input", { placeholder: "e.g. Evaluate pricing strategies for a new product launch" }), bloom = h("select", {}, BLOOM_LEVELS.map(l => h("option", { value: l, selected: l === "apply" }, l)));
    const targets = {}; BLOOM_LEVELS.forEach(l => (targets[l] = b.bloom_targets[l] ?? ""));
    const minIn = h("input", { type: "number", min: 1, max: 50, value: b.min_items_per_outcome, style: "max-width:80px" });
    const covBy = Object.fromEntries(cov.outcomes.map(o => [o.id, o]));
    return [h("div", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "margin:0;flex:1" }, "Learning outcomes"),
      h("button", { class: "ghost small", onclick: async ev => { ev.target.disabled = true; try { await POST(`/api/subjects/${sid}/outcomes/propose`); toast("Drafted - review and approve"); render(); } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, "Draft from syllabus with AI")),
      h("p", { class: "muted small" }, "Only approved outcomes steer question writing and count towards coverage."),
      b.outcomes.length ? h("table", {}, h("thead", {}, h("tr", {}, ["", "Outcome", "Bloom", "Approved items", "Status", ""].map(t => h("th", {}, t)))), h("tbody", {}, b.outcomes.map(o => { const c = covBy[o.id];
        return h("tr", {}, h("td", {}, h("b", {}, o.code)), h("td", {}, o.text), h("td", {}, o.bloom), h("td", {}, c ? h("span", { class: "pill " + (c.ok ? "ok" : "warn") }, c.items) : "-"), h("td", {}, h("span", { class: "pill " + (o.status === "approved" ? "ok" : "warn") }, o.status)),
          h("td", {}, h("button", { class: "ghost small", onclick: async () => { await PUT(`/api/outcomes/${o.id}`, { text: o.text, bloom: o.bloom, topic_id: o.topic_id, status: o.status === "approved" ? "draft" : "approved" }); render(); } }, o.status === "approved" ? "Unapprove" : "Approve"), " ",
            h("button", { class: "danger small", onclick: async () => { if (confirm("Delete this outcome? Items keep existing but lose the tag.")) { await api("DELETE", `/api/outcomes/${o.id}`); render(); } } }, "Delete"))); }))) : h("p", { class: "muted" }, "No outcomes yet."),
      h("div", { class: "row", style: "margin-top:10px" }, h("div", { class: "grow" }, text), bloom, h("button", { onclick: async () => { err.textContent = ""; try { await POST(`/api/subjects/${sid}/outcomes`, { text: text.value, bloom: bloom.value }); render(); } catch (e) { err.textContent = e.message; } } }, "Add outcome")), err),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Bloom mix of the approved bank"), h("p", { class: "muted small" }, "Optional target share (%) of approved items at each cognitive level."),
        h("table", {}, h("thead", {}, h("tr", {}, ["Level", "Target %", "Actual %", "Items"].map(t => h("th", {}, t)))), h("tbody", {}, cov.bloom.map(r => h("tr", {}, h("td", {}, r.level), h("td", {}, h("input", { type: "number", min: 0, max: 100, style: "width:80px", value: targets[r.level], oninput: e => (targets[r.level] = e.target.value) })),
          h("td", {}, h("span", { class: "pill " + (r.off ? "bad" : "") }, r.actual + "%")), h("td", {}, r.items))))),
        h("div", { class: "row", style: "margin-top:8px" }, h("span", {}, "Minimum approved items per outcome: "), minIn, h("button", { class: "small", onclick: async () => { const t = {}; BLOOM_LEVELS.forEach(l => { if (targets[l] !== "" && targets[l] != null) t[l] = +targets[l]; }); try { await PUT(`/api/subjects/${sid}/blueprint`, { bloom_targets: t, min_items_per_outcome: +minIn.value }); toast("Saved"); render(); } catch (e) { toast(e.message); } } }, "Save blueprint"))),
      h("div", { class: "card", style: cov.complete ? "border-color:var(--ok)" : "border-color:var(--warn-line)" }, h("h3", { style: "margin-top:0" }, cov.complete ? "Coverage complete" : "Coverage gaps"),
        cov.gaps.length ? h("ul", {}, cov.gaps.map(g => h("li", {}, g))) : h("p", { class: "muted" }, cov.outcomes.length ? "Every approved outcome has enough approved items." : "Approve some outcomes first."), h("a", { href: "#/bank/" + sid }, "Go to the question bank to generate items for an outcome"))];
  }

  async function pack() {
    const docs = await GET(`/api/subjects/${sid}/pack`), err = h("div", { class: "err" });
    const title = h("input", { placeholder: "Title, e.g. Tata Nano case (class 4)" }), kind = h("select", {}, ["case", "lecture", "data", "other"].map(k => h("option", { value: k }, k))), body = h("textarea", { style: "min-height:140px", placeholder: "Paste the text of a case, lecture notes, local data..." });
    const file = h("input", { type: "file", accept: ".txt,.md,.csv", onchange: e => { const f = e.target.files[0]; if (!f) return; const r = new FileReader(); r.onload = () => { body.value = String(r.result).slice(0, 60000); if (!title.value) title.value = f.name.replace(/\.[^.]+$/, ""); }; r.readAsText(f); } });
    return [h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Course pack"), h("p", { class: "muted small" }, "Material specific to your course. New questions are built on the most relevant documents and cite them, so answering needs engagement with this course, not just general knowledge. Text files only (.txt, .md, .csv) - paste PDFs' text."),
      docs.length ? h("table", {}, h("tbody", {}, docs.map(d => h("tr", {}, h("td", {}, h("b", {}, d.title)), h("td", {}, d.kind), h("td", {}, `${d.chars.toLocaleString()} characters`), h("td", {}, h("button", { class: "danger small", onclick: async () => { await api("DELETE", `/api/pack/${d.id}`); render(); } }, "Remove")))))) : h("p", { class: "muted" }, "No documents yet.")),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Add a document"), h("div", { class: "grid" }, h("div", { style: "grid-column:span 2" }, title), kind), h("div", { style: "margin:8px 0" }, file), body, err,
        h("div", { style: "margin-top:8px" }, h("button", { onclick: async () => { err.textContent = ""; try { await POST(`/api/subjects/${sid}/pack`, { title: title.value, kind: kind.value, text: body.value }); toast("Added"); render(); } catch (e) { err.textContent = e.message; } } }, "Add to course pack")))];
  }

  async function gold() {
    const st = await GET(`/api/subjects/${sid}/gold/status`), audit = await GET(`/api/subjects/${sid}/grader-audit`), th = st.thresholds;
    const panel = h("div");
    const marking = async t => {
      const cands = await GET(`/api/subjects/${sid}/gold/candidates?type_key=${t.type_key}&n=4`);
      panel.replaceChildren(h("div", { class: "card", style: "border-color:var(--brand)" }, h("h3", { style: "margin-top:0" }, `Blind marking - ${t.name}`), h("p", { class: "muted small" }, "Mark these real answers yourself first. You can't see the AI's mark here, which keeps the comparison honest."),
        cands.length ? cands.map(c => { const sc = h("input", { type: "number", min: 0, max: c.marks, step: 0.5, placeholder: `0-${c.marks}`, style: "max-width:100px" });
          return h("div", { class: "theme" }, h("div", { class: "q-prompt" }, c.prompt), c.exhibit && h("div", { class: "exhibit" }, md(c.exhibit)), h("pre", { class: "ans" }, c.answer_text), h("details", {}, h("summary", { class: "small" }, "Key & rubric"), h("pre", { class: "ans" }, c.answer_key + "\n\n" + c.rubric.map(r => `${r.criterion} (${r.max_marks}): ${r.descriptor || ""}`).join("\n"))),
            h("div", { class: "row" }, sc, h("span", { class: "muted" }, `/ ${c.marks}`), h("button", { class: "small", onclick: async ev => { try { await POST(`/api/subjects/${sid}/gold/from-question`, { question_id: c.question_id, faculty_score: +sc.value }); toast("Added to the gold set"); render(); } catch (e) { toast(e.message); } } }, "Add to gold set"))); })
          : h("p", { class: "muted" }, "No suitable graded answers yet (they need to be at least a few sentences). Students need to take some written assessments first, or add one manually."), h("button", { class: "ghost small", onclick: () => manual(t) }, "Add one manually instead")));
      window.scrollTo(0, document.body.scrollHeight);
    };
    const manual = t => {
      const f = { prompt: h("textarea", { style: "min-height:60px", placeholder: "Question" }), marks: h("input", { type: "number", value: 10, style: "max-width:90px" }), key: h("textarea", { style: "min-height:60px", placeholder: "Answer key / key points" }),
        rub: h("textarea", { style: "min-height:70px" }), ans: h("textarea", { style: "min-height:90px", placeholder: "A student-style answer" }), score: h("input", { type: "number", step: 0.5, style: "max-width:90px" }) };
      f.rub.value = "Accuracy | 5 | Correct concepts\nApplication | 5 | Applies to the case"; const err = h("div", { class: "err" });
      panel.replaceChildren(h("div", { class: "card", style: "border-color:var(--brand)" }, h("h3", { style: "margin-top:0" }, `Add a hand-marked answer - ${t.name}`), f.prompt, h("div", { class: "row" }, h("span", {}, "Marks"), f.marks), f.key, h("label", {}, "Rubric, one per line: criterion | max marks | descriptor"), f.rub, h("label", {}, "The answer"), f.ans,
        h("div", { class: "row" }, h("span", {}, "Your mark"), f.score), err, h("button", { onclick: async () => { err.textContent = ""; const rubric = f.rub.value.split("\n").map(l => l.split("|").map(x => x.trim())).filter(p => p[0] && p[1]).map(p => ({ criterion: p[0], max_marks: +p[1], descriptor: p[2] || "" }));
          try { await POST(`/api/subjects/${sid}/gold`, { type_key: t.type_key, payload: { prompt: f.prompt.value, marks: +f.marks.value, answer_key: f.key.value, rubric }, answer_text: f.ans.value, faculty_score: +f.score.value }); toast("Added"); render(); } catch (e) { err.textContent = e.message; } } }, "Add")));
      window.scrollTo(0, document.body.scrollHeight);
    };
    const runCard = t => {
      const r = t.run, busy = r && r.status === "running";
      return h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, t.name), h("div", { class: "muted small" }, `${t.gold_items}/${t.needed} hand-marked answers`)),
        h("span", { class: "pill " + (t.cleared ? "ok" : "warn") }, t.cleared ? "Cleared for Verified tests" : "Not cleared"),
        isAdmin ? h("label", { class: "small" }, h("input", { type: "checkbox", checked: t.gate_required, onchange: async e => { await PUT(`/api/subjects/${sid}/gate/${t.type_key}`, { required: e.target.checked }); toast(e.target.checked ? "Gate enforced" : "Gate off"); render(); } }), " Require clearance") : (t.gate_required ? h("span", { class: "pill" }, "Clearance required") : null)),
        h("p", { class: "small muted" }, t.reason), r && r.status === "done" ? h("div", { class: "row small" }, h("span", {}, `Last run: kappa ${r.qwk}`), h("span", {}, `average error ${r.mae_pct}% of marks`), h("span", {}, `bias ${r.bias_pct > 0 ? "+" : ""}${r.bias_pct}% (AI vs faculty)`), h("span", { class: "muted" }, `${r.n} answers · prompt ${r.prompt_version} · ${r.model}`)) : null,
        busy ? h("p", {}, h("span", { class: "spin" }), " Validation running...") : null,
        h("div", { class: "row" }, h("button", { class: "ghost small", onclick: () => marking(t) }, "Mark answers blind"), h("button", { class: "ghost small", onclick: () => manual(t) }, "Add manually"),
          h("button", { class: "small", disabled: busy || !t.gold_items, onclick: async ev => { ev.target.disabled = true; try { await POST(`/api/subjects/${sid}/gold/run`, { type_key: t.type_key }); toast("Validation started"); render(); } catch (e) { toast(e.message); ev.target.disabled = false; } } }, "Run validation")));
    };
    if (st.types.some(t => t.run && t.run.status === "running")) { const iv = setInterval(() => { if (!document.body.contains(root)) return clearInterval(iv); render(); }, 4000); timers.push(iv); }
    return [h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Is the grader as fair as you would be?"), h("p", { class: "muted small" }, `Hand-mark ${th.min_items}+ real answers per method. The AI grader marks the same answers blind; it is cleared for Verified tests only if agreement reaches kappa >= ${th.qwk} and average error <= ${th.mae_pct}% of marks. Any change of grading prompt or model withdraws clearance until you re-run. An admin switches enforcement on per method.`)),
      st.types.map(runCard), panel,
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Ongoing audit: how often do you overrule the AI?"), audit.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Method", "AI-marked answers", "Overridden", "Rate", "Direction", "Low confidence"].map(t => h("th", {}, t)))), h("tbody", {}, audit.map(a => h("tr", {}, h("td", {}, a.name), h("td", {}, a.graded), h("td", {}, a.overridden), h("td", {}, a.override_rate + "%"),
        h("td", {}, a.mean_override_pct == null ? "-" : `${a.mean_override_pct > 0 ? "+" : ""}${a.mean_override_pct}% (${a.mean_override_pct > 0 ? "AI too harsh" : "AI too lenient"})`), h("td", {}, a.low_confidence))))) : h("p", { class: "muted" }, "No AI-marked work yet."))];
  }

  async function items() {
    const out = h("div"); const draw = async apply => {
      const r = await POST(`/api/subjects/${sid}/item-analysis${apply ? "?apply=true" : ""}`);
      fill(out, r.items.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Item", "Attempts", "Avg score", "Discrimination", "Findings", "Status"].map(t => h("th", {}, t)))), h("tbody", {}, r.items.map(i => h("tr", {}, h("td", {}, i.prompt), h("td", {}, i.n), h("td", {}, i.difficulty == null ? "-" : Math.round(100 * i.difficulty) + "%"),
        h("td", {}, i.discrimination == null ? h("span", { class: "muted" }, `needs ${r.min_attempts}+`) : i.discrimination), h("td", {}, i.flags.length ? h("ul", { style: "margin:0;padding-left:16px" }, i.flags.map(f => h("li", {}, f))) : h("span", { class: "muted" }, "-")),
        h("td", {}, h("span", { class: "pill " + (i.status === "review" ? "bad" : i.status === "approved" ? "ok" : "") }, i.status), i.pull && i.status !== "review" ? h("div", { class: "small", style: "color:var(--bad)" }, "would be pulled") : null))))) : h("p", { class: "muted" }, "No bank items have been used in a test yet."));
    };
    await draw(false);
    return [h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Item analysis"), h("p", { class: "muted small" }, "Per bank item, from real attempts: average score, how well it separates stronger from weaker students, distractors nobody picks, and student reports. Items with negative discrimination or 3+ reports are pulled to 'review' (excluded from tests) when you apply."),
      h("div", { class: "row" }, h("button", { class: "ghost small", onclick: () => draw(false) }, "Refresh"), h("button", { class: "small", onclick: async () => { await draw(true); toast("Flags saved; clearly bad items pulled to review"); } }, "Save flags & pull bad items")), out)];
  }

  async function render() { fill(root, head(), await ({ blueprint, pack, gold, items }[tab] || blueprint)()); }
  await render(); setView(root);
}

// ---------- routes ----------
EXT.push(
  [/^#\/review(?:\/(\d+))?$/, m => viewReview(m[1] ? +m[1] : null), ["faculty", "admin"]],
  [/^#\/quality(?:\/(\d+))?(?:\/(blueprint|pack|gold|items))?$/, m => viewQuality(m[1] ? +m[1] : null, m[2]), ["faculty", "admin"]],
);

// ---------- syllabus editor (shared by admin and faculty): upload PDF/Word -> AI proposes units -> review -> save ----------
function syllabusCard(cur, bare) {
  const err = h("div", { class: "err" }), info = h("div", { class: "muted small" }), topicsBox = h("div");
  cur.topics = cur.topics || [];
  const raw = h("textarea", { style: "min-height:150px", placeholder: "Paste the full syllabus text here, or upload a PDF / Word file above…", oninput: e => (cur.syllabus_text = e.target.value) }); raw.value = cur.syllabus_text || "";
  const drawTopics = () => fill(topicsBox, cur.topics.map((t, i) => h("div", { class: "card", style: "margin:6px 0;padding:10px" }, h("div", { class: "row" },
    h("input", { style: "width:70px", type: "number", value: t.unit_no, oninput: e => (t.unit_no = +e.target.value) }), h("input", { style: "flex:1", value: t.title, placeholder: "Unit title", oninput: e => (t.title = e.target.value) }),
    h("button", { class: "danger small", onclick: () => { cur.topics.splice(i, 1); drawTopics(); } }, "Remove")),
    h("textarea", { style: "min-height:60px;margin-top:6px", placeholder: "Concepts / sub-topics covered", oninput: e => (t.content = e.target.value) }, t.content || ""))));
  drawTopics();
  const busy = (b, label, on) => { b.disabled = on; if (on) { b.dataset.l = b.textContent; b.textContent = label; } else b.textContent = b.dataset.l || b.textContent; };
  const fileIn = h("input", { type: "file", accept: ".pdf,.docx,.txt,.md,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain", style: "display:none", onchange: async e => {
    const f = e.target.files[0]; if (!f) return; err.textContent = ""; info.textContent = `Reading ${f.name}…`;
    if (f.size > 10 * 1024 * 1024) { err.textContent = "The file is larger than 10 MB."; info.textContent = ""; e.target.value = ""; return; }
    const fd = new FormData(); fd.append("file", f);
    try {
      const r = await api("POST", `/api/subjects/${cur.id}/syllabus/upload`, fd);
      raw.value = r.text; cur.syllabus_text = r.text; cur.topics = r.topics; drawTopics();
      info.textContent = `${r.filename}: ${r.chars.toLocaleString()} characters read${r.truncated ? " (long file - only the first 60,000 characters were kept)" : ""}. ${r.topics.length ? `${r.topics.length} units proposed - review them below, then press Save syllabus.` : (r.note || "")}`;
    } catch (ex) { err.textContent = ex.message; info.textContent = ""; }
    e.target.value = "";
  } });
  const card = h("div", { class: bare ? "" : "card" }, bare ? null : h("h2", { style: "margin-top:0" }, "Syllabus"),
    h("p", { class: "sub" }, "Upload the course outline (PDF or Word), or paste it. The AI proposes the units; nothing changes until you review them and press Save. Saving keeps existing units (and what is linked to them) when titles match."),
    h("div", { class: "row", style: "margin-bottom:8px" }, fileIn, h("button", { onclick: () => fileIn.click() }, "Upload PDF / Word file"), info), raw,
    h("div", { class: "row", style: "margin:8px 0" },
      h("button", { class: "ghost", onclick: async ev => { const b = ev.target; err.textContent = ""; busy(b, "Structuring…", true); try { const r = await POST("/api/subjects/syllabus/parse", { text: raw.value }); cur.topics = r.topics; drawTopics(); toast(`${r.topics.length} units proposed - review, then save`); } catch (e) { err.textContent = e.message; } busy(b, "", false); } }, "Structure with AI"),
      h("button", { class: "ghost", onclick: () => { cur.topics.push({ unit_no: cur.topics.length + 1, title: "", content: "", outcomes: "" }); drawTopics(); } }, "Add unit")),
    topicsBox, err,
    h("button", { onclick: async () => { err.textContent = ""; try { const saved = await PUT(`/api/subjects/${cur.id}/syllabus`, { syllabus_text: raw.value, topics: cur.topics.filter(t => t.title.trim()) }); cur.topics = saved.topics; drawTopics(); toast("Syllabus saved"); } catch (e) { err.textContent = e.message; } } }, "Save syllabus"));
  return card;
}
