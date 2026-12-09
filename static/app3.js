/* Symbiosis — part 3 (Phase B): mastery map & re-tests, predict-your-score, feedback uptake, faculty class insights. */
"use strict";

const STATUS_TEXT = { not_started: "Not started", weak: "Needs work", developing: "Developing", secure: "Secure", mastered: "Mastered" };
const statusPill = s => h("span", { class: "pill " + s }, STATUS_TEXT[s] || s);
const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  kids.flat().forEach(k => k != null && el.append(k));
  return el;
}
const heatCls = p => (p == null ? "h-none" : p >= 70 ? "h-good" : p >= 45 ? "h-mid" : "h-low");

// ---------- predict-your-score (shown before every submit) ----------
function askPrediction() {
  return new Promise(resolve => {
    let v = 60;
    const out = h("span", { class: "big-num" }, v + "%");
    const range = h("input", { type: "range", min: 0, max: 100, step: 5, value: v, "aria-label": "Predicted score in percent", oninput: e => { v = +e.target.value; out.textContent = v + "%"; } });
    const done = val => { bg.remove(); document.removeEventListener("keydown", esc); resolve(val); };
    const esc = e => { if (e.key === "Escape") done(undefined); };
    const bg = h("div", { class: "modal-bg", role: "dialog", "aria-modal": "true" }, h("div", { class: "modal" },
      h("h2", { style: "margin-top:0" }, "Before you submit"),
      h("p", {}, "How much do you expect to score? Honest forecasts train you to spot your own gaps - your forecast is compared with your result and never counts against you."),
      h("div", { style: "text-align:center;margin:10px 0" }, out), range,
      h("p", { class: "muted small" }, "You can't change your answers after submitting."),
      h("div", { class: "row" }, h("button", { onclick: () => done(v) }, "Submit for grading"), h("button", { class: "ghost", onclick: () => done(undefined) }, "Keep working"))));
    document.addEventListener("keydown", esc);
    document.body.append(bg); range.focus();
  });
}

function predictionNote(res, staff) {
  if (res.predicted_percent == null) return null;
  const actual = (res.report || {}).percent ?? pct(res.total, res.max_total), gap = Math.round(res.predicted_percent - actual);
  const who = staff ? "The student predicted" : "You predicted";
  const msg = Math.abs(gap) <= 10 ? "a well-calibrated forecast." : gap > 0 ? `${gap} points too optimistic - re-check your answers against the key next time before submitting.` : `${-gap} points too modest - you know more than you gave yourself credit for.`;
  return h("div", { class: "exhibit" }, h("b", {}, "Prediction vs result: "), `${who} ${Math.round(res.predicted_percent)}% and scored ${Math.round(actual)}% - ${msg}`);
}

// ---------- feedback uptake ----------
function uptakeBlock(res, staff) {
  const root = h("div", { class: "card", style: "border-color:var(--brand)" });
  const u0 = res.uptake;
  if (staff) {
    fill(root, h("h3", { style: "margin-top:0" }, "Feedback uptake"),
      u0.status === "not_needed" ? h("p", { class: "muted" }, "Nothing needed fixing (all questions at or above 75%).")
        : [h("p", {}, h("b", {}, "Weakest point: "), `${u0.topic || "-"} (${Math.round(u0.original_percent)}%) - ${u0.weakness}`),
          h("p", {}, h("b", {}, "Student's plan: "), u0.plan_text || h("i", {}, "not written yet")),
          u0.status === "graded" ? h("p", {}, h("b", {}, "Re-try: "), `${Math.round(u0.retry_percent)}% (${u0.improvement >= 0 ? "+" : ""}${u0.improvement} points)`) : h("p", { class: "muted" }, "Re-try: " + u0.status.replace("_", " "))]);
    return root;
  }
  let poll = null;
  async function draw(u) {
    clearInterval(poll);
    if (u.status === "preparing" || u.status === "grading") {
      fill(root, h("h3", { style: "margin-top:0" }, "Act on your feedback"), h("p", {}, h("span", { class: "spin" }), u.status === "grading" ? "Marking your re-try…" : "Preparing your re-try question…"));
      poll = setInterval(async () => { try { const n = await GET(`/api/assessments/${res.id}/uptake`); if (n.status !== u.status) { clearInterval(poll); draw(n); } } catch { /* retry */ } }, 2500);
      timers.push(poll);
      return;
    }
    if (u.status === "not_needed") return fill(root, h("h3", { style: "margin-top:0" }, "Act on your feedback"), h("p", {}, "Nothing to fix here: every question scored 75% or more. Your next re-test will check it still holds."));
    const head = [h("h3", { style: "margin-top:0" }, "Act on your feedback"), h("p", { class: "muted" }, "Feedback only helps if you use it. Two quick steps on your weakest point: ", h("b", {}, `${u.topic || "your lowest-scoring answer"} (${Math.round(u.original_percent)}%)`), ".")];
    if (u.status === "graded") {
      return fill(root, head, h("div", { class: "row" }, h("div", {}, h("div", { class: "muted small" }, "Before"), h("div", { class: "big-num" }, Math.round(u.original_percent) + "%")), h("div", { style: "font-size:24px" }, "→"),
        h("div", {}, h("div", { class: "muted small" }, "Re-try"), h("div", { class: "big-num" }, Math.round(u.retry_percent) + "%")), h("span", { class: "pill " + (u.improvement > 0 ? "ok" : u.improvement < 0 ? "bad" : "warn") }, `${u.improvement > 0 ? "+" : ""}${u.improvement} points`)),
        h("div", { class: "exhibit" }, h("b", {}, "Your plan: "), u.plan_text), h("div", { class: "q-prompt" }, u.retry.prompt), h("pre", { class: "ans" }, u.retry_answer),
        u.feedback && h("div", { class: "fb" }, h("b", {}, "Feedback: "), u.feedback, u.how_to_improve ? " " + u.how_to_improve : ""),
        h("ul", {}, (u.points || []).map(p => h("li", {}, `${p.level === "full" ? "✓" : p.level === "partial" ? "~" : "✗"} ${p.point}`))));
    }
    const err = h("div", { class: "err" });
    if (u.status === "ready" || u.status === "failed") {
      const ta = h("textarea", { style: "min-height:80px", placeholder: "e.g. I'll apply each framework to the numbers in the case instead of just defining it, and check my working against the key." });
      return fill(root, head, h("label", {}, "Step 1 - What exactly will you do differently? (one or two sentences)"), ta, err,
        u.status === "failed" ? h("p", { class: "muted small" }, "A re-try question couldn't be prepared this time; your plan is still recorded for your faculty.") : null,
        h("div", { style: "margin-top:8px" }, h("button", { onclick: async ev => { ev.target.disabled = true; try { draw(await POST(`/api/assessments/${res.id}/uptake/plan`, { plan_text: ta.value })); } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, u.status === "failed" ? "Save plan" : "Save plan and unlock the re-try")));
    }
    // plan_saved: show the re-try question
    const ta = h("textarea", { style: "min-height:110px", placeholder: "Answer in your own words (3-6 sentences)…" });
    fill(root, head, h("div", { class: "exhibit" }, h("b", {}, "Your plan: "), u.plan_text), h("label", {}, "Step 2 - A fresh question on the same skill (not marked towards your score)"), u.retry.exhibit && h("div", { class: "exhibit" }, md(u.retry.exhibit)), h("div", { class: "q-prompt" }, u.retry.prompt), ta,
      u.error ? h("div", { class: "err" }, u.error) : null, err, h("div", { style: "margin-top:8px" }, h("button", { onclick: async ev => { if (!ta.value.trim()) return (err.textContent = "Write an answer first."); ev.target.disabled = true; try { await POST(`/api/assessments/${res.id}/uptake/retry`, { answer: ta.value }); draw({ status: "grading" }); } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, "Submit re-try")));
  }
  draw(u0);
  return root;
}

// ---------- student: mastery map ----------
function calibrationChart(cal) {
  const pts = cal.points || [];
  if (!pts.length) return h("p", { class: "muted" }, "No forecasts yet - you'll be asked to predict your score each time you submit.");
  const W = 560, H = 200, L = 34, B = 24, T = 10, n = pts.length, x = i => L + (n === 1 ? (W - L - 10) / 2 : i * (W - L - 16) / (n - 1)), y = v => T + (H - T - B) * (1 - v / 100);
  const line = (key, color, dash) => svg("polyline", { fill: "none", stroke: color, "stroke-width": 2, "stroke-dasharray": dash || "", points: pts.map((p, i) => `${x(i)},${y(p[key])}`).join(" ") });
  const dots = (key, color) => pts.map((p, i) => svg("circle", { cx: x(i), cy: y(p[key]), r: 4, fill: color }, svg("title", {}, `${p.date}: ${key} ${p[key]}%`)));
  const s = svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": `Predicted versus actual score over ${n} attempts. ${cal.label || ""}` },
    [0, 50, 100].map(v => [svg("line", { x1: L, x2: W - 6, y1: y(v), y2: y(v), stroke: "var(--line)" }), svg("text", { x: 2, y: y(v) + 4 }, v + "%")]),
    line("predicted", "var(--warn)", "5 4"), line("actual", "var(--brand)"), dots("predicted", "var(--warn)"), dots("actual", "var(--brand)"),
    svg("text", { x: L, y: H - 6 }, "older"), svg("text", { x: W - 40, y: H - 6 }, "latest"));
  return h("div", {}, s, h("div", { class: "small muted" }, "Amber dashed = what you predicted · Blue = what you scored"));
}

function topicRows(topics) {
  return topics.map(t => h("div", { class: "mrow" },
    h("div", {}, h("b", {}, `Unit ${t.unit_no}: ${t.title}`), t.formats && t.formats.length ? h("div", { class: "muted small" }, `${t.evidence_count} attempt${t.evidence_count > 1 ? "s" : ""} · formats: ${t.formats.map(k => (TYPES.find(x => x.key === k) || {}).name || k).join(", ")}`) : null),
    h("div", {}, statusPill(t.status)), h("div", {}, t.latest_percent != null ? [bar(t.latest_percent), h("div", { class: "small muted" }, `latest ${Math.round(t.latest_percent)}%`)] : "", (t.reasons || []).map(r => h("div", { class: "small muted" }, r))),
    h("div", { class: "small" }, t.due_at && t.status !== "not_started" ? (t.due ? h("b", { style: "color:var(--warn)" }, "Re-test due") : "Next re-test " + fdt(t.due_at)) : "")));
}

async function viewMastery(sid) {
  if (!sid) {
    const subs = await GET("/api/mastery");
    return setView(h("h1", {}, "My mastery"), h("p", { class: "sub" }, "A topic only counts as mastered when you've passed it on different days, in different formats, including a timed unassisted attempt."),
      subs.length ? subs.map(s => h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, `${s.code} - ${s.name}`), h("div", { class: "row", style: "margin-top:6px" }, ["mastered", "secure", "developing", "weak", "not_started"].filter(k => s.counts[k]).map(k => h("span", { class: "pill " + k }, `${s.counts[k]} ${STATUS_TEXT[k].toLowerCase()}`)))),
        s.due_count ? h("span", { class: "pill warn" }, `${s.due_count} due`) : null, h("a", { class: "btn", href: `#/mastery/${s.subject_id}`, style: "text-decoration:none" }, "Open")))) : h("div", { class: "card muted" }, "Your mastery map appears once your subjects have a syllabus."));
  }
  const m = await GET(`/api/mastery/${sid}`); const err = h("div", { class: "err" });
  setView(h("a", { href: "#/mastery" }, "← All subjects"), h("h1", {}, `${m.code} - ${m.subject}`),
    h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, m.due_count ? `${m.due_count} topic${m.due_count > 1 ? "s" : ""} due for a re-test` : "No re-tests due right now"),
      h("div", { class: "muted small" }, "A re-test is 4 fresh questions in a new format, 15 minutes, test-mode locked. Spacing: 3 → 7 → 21 days after each pass.")),
      h("button", { disabled: !m.due_count, onclick: async ev => { ev.target.disabled = true; try { const r = await POST(`/api/mastery/${sid}/retest`, {}); location.hash = `#/a/${r.id}`; } catch (e) { err.textContent = e.message; ev.target.disabled = false; } } }, "Start re-test")), err),
    h("div", { class: "card" }, topicRows(m.topics)),
    h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Your forecasting"), m.calibration.label && h("p", {}, m.calibration.label), calibrationChart(m.calibration),
      m.calibration.n ? h("p", { class: "small muted" }, `Average gap ${m.calibration.mean_gap > 0 ? "+" : ""}${m.calibration.mean_gap} points · typical miss ${m.calibration.mean_abs_gap} points`) : null));
}

// ---------- faculty / admin: class insights ----------
async function viewInsights(sid) {
  const subjects = await GET("/api/subjects"); if (!subjects.length) return setView(h("div", { class: "card" }, "No subjects assigned."));
  sid = sid || subjects[0].id; const subj = subjects.find(s => s.id === sid) || subjects[0]; sid = subj.id;
  const schedules = (await GET("/api/schedules")).filter(s => s.subject_id === sid); let sch = ""; const root = h("div");
  async function render() {
    const q = sch ? `?schedule_id=${sch}` : "";
    const d = await GET(`/api/insights/${sid}${q}`); const up = d.uptake;
    const busy = h("span", {});
    fill(root, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, "Class insights"), h("p", { class: "sub" }, "What the batch has and hasn't understood - use it before the next lecture.")),
      h("select", { style: "max-width:280px", onchange: e => { location.hash = `#/insights/${e.target.value}`; } }, subjects.map(s => h("option", { value: s.id, selected: s.id === sid }, `${s.code} - ${s.name}`))),
      h("select", { style: "max-width:240px", onchange: e => { sch = e.target.value; render(); } }, h("option", { value: "" }, "All graded work"), schedules.map(s => h("option", { value: s.id, selected: String(s.id) === String(sch) }, s.title)))),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, `Topic heat-map (${d.n_students} student${d.n_students === 1 ? "" : "s"} with graded work)`),
        h("table", { class: "heat" }, h("thead", {}, h("tr", {}, ["Topic", "Avg latest", "Assessed", "Below 50%", "Mastery spread"].map(t => h("th", {}, t)))),
          h("tbody", {}, d.topics.map(t => h("tr", {}, h("td", {}, `Unit ${t.unit_no}: ${t.title}`), h("td", { class: heatCls(t.avg) }, t.avg == null ? "-" : Math.round(t.avg) + "%"), h("td", {}, t.students || "-"),
            h("td", { class: t.students ? heatCls(100 - t.below_50_pct * 1.4) : "h-none" }, t.students ? `${t.below_50} (${t.below_50_pct}%)` : "-"),
            h("td", {}, ["mastered", "secure", "developing", "weak"].filter(k => t.states[k]).map(k => h("span", { class: "pill " + k, style: "margin-right:4px" }, `${t.states[k]} ${STATUS_TEXT[k].toLowerCase()}`)))))))),
      h("div", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "margin:0;flex:1" }, "Misconceptions to re-teach"),
        h("button", { class: "ghost small", onclick: async ev => { ev.target.disabled = true; busy.replaceChildren(h("span", { class: "spin" }), " Analysing the batch's mistakes…"); try { await POST(`/api/insights/${sid}/digest${q}`); render(); } catch (e) { busy.textContent = e.message; ev.target.disabled = false; } } }, d.digest ? "Refresh analysis" : "Analyse mistakes"), busy),
        d.digest ? [h("p", { class: "muted small" }, `Based on ${d.digest.n_evidence} recorded mistakes from ${d.digest.n_students} students · ${fdt(d.digest.generated_at)}. Percentages are counted from student records; the AI only groups similar mistakes.`),
          d.digest.themes.length ? d.digest.themes.map(t => h("div", { class: "theme" }, h("div", { class: "row" }, h("b", { class: "grow" }, t.theme), h("span", { class: "pill " + (t.share_pct >= 40 ? "bad" : t.share_pct >= 20 ? "warn" : "") }, `${t.share_pct}% of the batch (${t.n_students})`)),
            h("div", {}, t.explanation), t.topic && h("div", { class: "muted small" }, "Topic: " + t.topic), t.reteach && h("div", { class: "exhibit" }, h("b", {}, "Re-teach: "), t.reteach), (t.examples || []).length ? h("details", {}, h("summary", { class: "small" }, "Examples from marking"), h("ul", {}, t.examples.map(x => h("li", {}, x)))) : null)) : h("p", { class: "muted" }, "No recurring misconceptions found.")]
          : h("p", { class: "muted" }, "Not analysed yet. This groups the marker's recorded mistakes into themes (one AI call).")),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Is feedback being used?"),
        up.with_weak_point ? h("div", { class: "grid" }, [["Results with a weak point", up.with_weak_point], ["Wrote a plan", `${up.plan_rate}%`], ["Completed the re-try", `${up.retry_rate}%`], ["Average re-try gain", up.avg_improvement == null ? "-" : (up.avg_improvement > 0 ? "+" : "") + up.avg_improvement + " pts"], ["Improved on re-try", up.improved_pct == null ? "-" : up.improved_pct + "%"]].map(([a, b]) => h("div", {}, h("div", { class: "muted small" }, a), h("div", { class: "big-num" }, b)))) : h("p", { class: "muted" }, "No uptake data yet.")),
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Students who may need help"),
        d.students_needing_help.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Average", "Why", ""].map(t => h("th", {}, t)))), h("tbody", {}, d.students_needing_help.map(s => h("tr", {}, h("td", {}, s.name, h("div", { class: "muted small" }, `${s.programme || ""} Y${s.year || ""}`)), h("td", {}, s.avg == null ? "-" : Math.round(s.avg) + "%"), h("td", {}, s.reasons.join(" · ")), h("td", {}, h("a", { href: `#/insights/${sid}/student/${s.student_id}` }, "Mastery map")))))) : h("p", { class: "muted" }, "No one is flagged. (Flags: 2+ weak topics, an average under 50%, or 3+ overdue re-tests.)")));
  }
  await render(); setView(root);
}

async function viewStudentMastery(sid, stid) {
  const m = await GET(`/api/insights/${sid}/students/${stid}`);
  setView(h("a", { href: `#/insights/${sid}` }, "← Class insights"), h("h1", {}, m.student.name), h("p", { class: "sub" }, `${m.subject} · ${m.student.programme} Year ${m.student.year}`),
    h("div", { class: "card" }, topicRows(m.topics)), h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "Forecasting"), m.calibration.label && h("p", {}, m.calibration.label), calibrationChart(m.calibration)));
}

EXT.push(
  [/^#\/mastery(?:\/(\d+))?$/, m => viewMastery(m[1] ? +m[1] : null), ["student"]],
  [/^#\/insights(?:\/(\d+))?$/, m => viewInsights(m[1] ? +m[1] : null), ["faculty", "admin"]],
  [/^#\/insights\/(\d+)\/student\/(\d+)$/, m => viewStudentMastery(+m[1], +m[2]), ["faculty", "admin"]],
);
