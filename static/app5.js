/* Symbiosis — part 5: product UI layer. Theme (light/dark), icons, app shell navigation, public landing + sign-in, role dashboards.
   Loaded last: it redefines nav(), viewAuth() and viewDashboard() from app.js and registers the staff overview. */
"use strict";

// ---------- icons (static SVG strings only; never built from user text) ----------
const ICONS = {
  home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
  target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
  clipboard: '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M9 14l2 2 4-4"/>',
  users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.9"/><path d="M16 3.1a4 4 0 0 1 0 7.8"/>',
  layers: '<path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/>',
  chart: '<path d="M12 20V10M18 20V4M6 20v-4"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v4M15 1v4M9 19v4M15 19v4M1 9h4M1 15h4M19 9h4M19 15h4"/>',
  cap: '<path d="M22 10L12 5 2 10l10 5 10-5z"/><path d="M6 12v5c3 2 9 2 12 0v-5"/>',
  spark: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
  trend: '<path d="M23 6l-9.5 9.5-5-5L1 18"/><path d="M17 6h6v6"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  check: '<path d="M20 6L9 17l-5-5"/>',
  alert: '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M17 8l-5-5-5 5M12 3v12"/>',
  scale: '<path d="M12 3v18M5 7h14"/><path d="M5 7l-3 7a4 4 0 0 0 6 0L5 7zM19 7l-3 7a4 4 0 0 0 6 0l-3-7z"/>',
};
function icon(name, extra) {
  const t = document.createElement("template");
  t.innerHTML = `<svg class="ic ${extra || ""}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;
  return t.content.firstChild;
}
const LOGO_MARK = '<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M5 17c3-9 6-9 9 0s6 9 9 0" fill="none"/></svg>';
function logo(href) {
  const a = h("a", { class: "logo", href: href || "#/" }, h("i"), "Symbiosis");
  const t = document.createElement("template"); t.innerHTML = LOGO_MARK; a.firstChild.append(t.content.firstChild);
  return a;
}

// ---------- theme ----------
const themeNow = () => document.documentElement.getAttribute("data-theme") || "light";
function themeButton() {
  const b = h("button", { class: "iconbtn", title: "Switch light / dark mode", "aria-label": "Switch light or dark mode" });
  const paint = () => fill(b, icon(themeNow() === "dark" ? "sun" : "moon"));
  b.addEventListener("click", () => { const t = themeNow() === "dark" ? "light" : "dark"; document.documentElement.setAttribute("data-theme", t); try { localStorage.setItem("sym-theme", t); } catch { /* private mode */ } paint(); });
  paint(); return b;
}

// ---------- app shell ----------
const NAVCOUNT = { t: 0, n: 0 };
function navGroups() {
  if (ME.role === "student") return [{ links: [["#/", "Dashboard", "home"], ["#/new", "Practice", "spark"], ["#/mastery", "My mastery", "target"]] }];
  const staff = [
    { links: [["#/", "Overview", "home"]] },
    { title: "Assess", links: [["#/tests", "Tests", "clipboard"], ["#/bank", "Question bank", "layers"]] },
    { title: "Insight", links: [["#/faculty", "Attempts", "file"], ["#/insights", "Class insights", "chart"], ["#/review", "Review", "inbox"], ["#/quality", "Quality", "shield"]] },
  ];
  staff.push(ME.role === "admin"
    ? { title: "Administration", links: [["#/admin/subjects", "Subjects & syllabus", "book"], ["#/admin/users", "Users", "users"], ["#/admin/ai", "AI provider", "cpu"]] }
    : { title: "Manage", links: [["#/faculty/subjects", "My subjects", "book"]] });
  return staff;
}
function activeHref(groups) {
  const cur = (location.hash || "#/").split("?")[0]; let best = "";
  for (const g of groups) for (const [href] of g.links) {
    const hit = cur === href || (href !== "#/" && cur.startsWith(href + "/"));
    if (hit && href.length > best.length) best = href;
  }
  if (!best && ME.role === "student" && /^#\/(a|test)\//.test(cur)) best = "#/";
  return best;
}
function paintBadge() { document.querySelectorAll("[data-badge=review]").forEach(b => { b.textContent = NAVCOUNT.n; b.style.display = NAVCOUNT.n ? "" : "none"; }); }
function nav() {
  document.body.classList.toggle("public", !ME);
  document.body.classList.remove("navopen");
  const side = $("#side"), top = $("#nav");
  if (!ME) { side.replaceChildren(); top.replaceChildren(); return; }
  const groups = navGroups(), on = activeHref(groups);
  let crumb = "Symbiosis";
  fill(side, logo("#/"), groups.map(g => [g.title ? h("div", { class: "navgrp" }, g.title) : null, g.links.map(([href, label, ic]) => {
    if (href === on) crumb = label;
    return h("a", { class: "navlink" + (href === on ? " on" : ""), href }, icon(ic), h("span", {}, label), href === "#/review" ? h("span", { class: "badge", "data-badge": "review", style: "display:none" }) : null);
  })]), h("div", { class: "side-foot" }, "Symbiosis · AI assessments"));
  const initials = ME.name.split(/\s+/).map(w => w[0]).slice(0, 2).join("").toUpperCase();
  fill(top, h("button", { class: "iconbtn", id: "menu", "aria-label": "Open menu", onclick: () => document.body.classList.toggle("navopen") }, icon("menu")),
    h("span", { class: "crumb" }, crumb), h("span", { style: "flex:1" }), themeButton(),
    h("div", { class: "userchip" }, h("span", { class: "avatar" }, initials), h("div", {}, h("b", {}, ME.name), h("span", {}, ME.role + (ME.programme ? ` · ${ME.programme} Y${ME.year}` : "")))),
    h("button", { class: "iconbtn", title: "Sign out", "aria-label": "Sign out", onclick: async () => { await POST("/api/auth/logout"); ME = null; NAVCOUNT.t = 0; location.hash = "#/login"; route(); } }, icon("logout")));
  $("#scrim").onclick = () => document.body.classList.remove("navopen");
  if (ME.role !== "student") {
    if (Date.now() - NAVCOUNT.t > 20000) {
      NAVCOUNT.t = Date.now();
      Promise.all([GET("/api/oral?status=pending"), GET("/api/appeals?status=open")]).then(([o, a]) => { NAVCOUNT.n = o.length + a.length; paintBadge(); }).catch(() => {});
    }
    paintBadge();
  }
}
function showSkeleton() {
  $("#app").replaceChildren(h("div", { class: "skel", style: "width:34%;height:30px" }), h("div", { class: "skel", style: "width:58%" }),
    h("div", { class: "stats" }, [1, 2, 3, 4].map(() => h("div", { class: "skel", style: "height:84px;border-radius:12px;margin:0" }))), h("div", { class: "skel", style: "height:240px;border-radius:12px" }));
}

// ---------- public landing + sign in ----------
function viewAuth(mode) {
  const isReg = mode === "register", err = h("div", { class: "err", role: "alert" });
  const val = n => $("#" + n).value.trim();
  const jump = id => { const el = document.getElementById(id); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); };
  const pw = h("input", { id: "pw", type: "password", autocomplete: isReg ? "new-password" : "current-password", placeholder: isReg ? "At least 8 characters" : "Your password" });
  const showBtn = h("button", { type: "button", class: "ghost small", onclick: () => { pw.type = pw.type === "password" ? "text" : "password"; showBtn.textContent = pw.type === "password" ? "Show" : "Hide"; } }, "Show");
  const submit = h("button", { class: "fullbtn", onclick: async ev => {
    const b = ev.currentTarget; b.disabled = true; err.textContent = ""; const label = b.textContent; b.textContent = isReg ? "Creating account…" : "Signing in…";
    try {
      ME = isReg ? await POST("/api/auth/register", { name: val("name"), email: val("email"), password: $("#pw").value, programme: $("#prog").value, year: +$("#year").value })
        : await POST("/api/auth/login", { email: val("email"), password: $("#pw").value });
      location.hash = "#/"; route();
    } catch (e) { err.textContent = e.message; b.disabled = false; b.textContent = label; }
  } }, isReg ? "Create account" : "Sign in");
  const card = h("div", { class: "authcard", id: "auth" },
    h("div", { class: "seg" }, h("a", { href: "#/login", class: isReg ? "" : "on" }, "Sign in"), h("a", { href: "#/register", class: isReg ? "on" : "" }, "Create account")),
    h("h2", {}, isReg ? "Create your student account" : "Welcome back"), h("p", { class: "sub", style: "margin-bottom:6px" }, isReg ? "Takes a minute. Faculty and admin accounts are created by your institute." : "Sign in to continue to your dashboard."),
    isReg ? [h("label", { for: "name" }, "Full name"), h("input", { id: "name", autocomplete: "name", placeholder: "e.g. Aanya Sharma" })] : null,
    h("label", { for: "email" }, "Email"), h("input", { id: "email", type: "email", autocomplete: "email", placeholder: "you@institute.edu" }),
    h("label", { for: "pw" }, "Password"), h("div", { class: "pwwrap" }, pw, showBtn),
    isReg ? h("div", { class: "row" }, h("div", { class: "grow" }, h("label", { for: "prog" }, "Programme"), h("select", { id: "prog" }, h("option", {}, "MBA"), h("option", {}, "PGDM"))),
      h("div", { class: "grow" }, h("label", { for: "year" }, "Year"), h("select", { id: "year" }, h("option", { value: 1 }, "First year"), h("option", { value: 2 }, "Second year")))) : null,
    err, submit);
  card.addEventListener("keydown", e => { if (e.key === "Enter") submit.click(); });
  const feat = (ic, t, p) => h("div", { class: "feat" }, h("div", { class: "ico" }, icon(ic)), h("h3", {}, t), h("p", {}, p));
  const role = (ic, t, items) => h("div", { class: "role" }, h("h3", {}, h("span", { class: "stat" , style: "padding:0;border:0;box-shadow:none;background:none;display:inline-flex" }, h("span", { class: "ico" }, icon(ic))), t), h("ul", {}, items.map(i => h("li", {}, i))));
  setView(
    h("div", { class: "pub-nav" }, logo("#/login"), h("span", { class: "sp" }),
      h("a", { class: "lnk", onclick: () => jump("features") }, "Features"), h("a", { class: "lnk", onclick: () => jump("how") }, "How it works"), h("a", { class: "lnk", onclick: () => jump("roles") }, "Who it's for"),
      themeButton(), h("a", { class: "btn", href: "#/register", style: "margin-left:8px", onclick: () => setTimeout(() => jump("auth"), 50) }, "Get started")),
    h("section", { class: "hero" }, h("div", { class: "hero-in" },
      h("div", {}, h("span", { class: "eyebrow" }, icon("spark"), "AI assessment for MBA & PGDM programmes"),
        h("h1", {}, "Assessments that prove ", h("span", { class: "grad" }, "real understanding"), "."),
        h("p", { class: "lead" }, "Symbiosis turns your syllabus into rigorous, fairly graded assessments — and every result into a learning loop students actually act on."),
        h("ul", { class: "checks" }, ["Answer-then-defend questions that expose borrowed answers", "Two independent AI markers, validated against your own gold-standard marks", "Mastery maps and spaced re-tests instead of one-off scores"].map(t => h("li", {}, icon("check"), t)))),
      card)),
    h("div", { class: "strip" }, [["17", "assessment types"], ["2 + 1", "independent markers + adjudicator"], ["3 · 7 · 21", "day spaced re-tests"], ["100%", "faculty-controlled"]].map(([b, t]) => h("span", {}, h("b", {}, b), t))),
    h("section", { class: "sect", id: "features" }, h("h2", {}, "Built for assessment you can defend"), h("p", { class: "cap" }, "Rigour for faculty, clarity for students, and an audit trail behind every mark."),
      h("div", { class: "feats" },
        feat("shield", "Verified assessments", "Students defend their own answers in short follow-up questions. Locked test mode, process signals and supervised sessions back it up."),
        feat("scale", "Fair, auditable grading", "Dual marking with adjudication, a gold-set gate that shows how closely the AI agrees with faculty, full audit trails and student appeals."),
        feat("target", "Mastery, not marks", "A topic counts as mastered only when passed on different days, in different formats, unassisted — then kept fresh with spaced re-tests."),
        feat("layers", "Syllabus-aligned bank", "Upload a PDF or Word syllabus, set learning outcomes and Bloom targets, add course packs, and mix approved questions with fresh AI ones."),
        feat("chart", "Insight before the next lecture", "Class misconception heat-maps, item analysis, and a short list of students who need help — counted from real records."),
        feat("spark", "Every format you need", "From multiple choice and short answers to case analyses and numerical problems, each with its own rubric and per-student numbers."))),
    h("section", { class: "sect alt", id: "how" }, h("h2", {}, "How it works"), h("p", { class: "cap" }, "Three steps from syllabus to measurable progress."),
      h("div", { class: "steps" },
        h("div", { class: "step" }, h("h3", {}, "Set up the course"), h("p", {}, "Upload the syllabus, define outcomes, add course material, and choose how much comes from the approved bank versus fresh AI questions.")),
        h("div", { class: "step" }, h("h3", {}, "Assess"), h("p", {}, "Schedule timed tests or let students practise. They pick a method, answer, defend, and get an instant, criterion-by-criterion result.")),
        h("div", { class: "step" }, h("h3", {}, "Improve"), h("p", {}, "Students act on feedback and return for spaced re-tests; faculty see where the class is stuck and who needs help.")))),
    h("section", { class: "sect", id: "roles" }, h("h2", {}, "One platform, three roles"), h("p", { class: "cap" }, "Everyone sees what matters to them."),
      h("div", { class: "roles" },
        role("cap", "Students", ["Instant, detailed feedback on every answer", "A personal mastery map and re-test schedule", "Predict-your-score calibration", "Appeal a mark with a clear audit trail"]),
        role("clipboard", "Faculty", ["Schedule tests with group overrides", "Curate the question bank and blueprint", "Review queue for oral checks and appeals", "Download results as CSV, HTML or JSON"]),
        role("sliders", "Admins", ["Manage subjects, syllabi and users", "Choose and monitor the AI provider", "Enforce the grader-validation gate", "Run supervised anchor sessions"]))),
    h("div", { class: "cta" }, h("h2", {}, "See the learning loop in action"), h("p", {}, "Create a student account in under a minute, or sign in if you already have one."),
      h("button", { onclick: () => { location.hash = "#/register"; setTimeout(() => jump("auth"), 60); } }, "Create an account")),
    h("footer", { class: "pub-foot" }, logo("#/login"), h("span", { class: "sp" }), h("span", {}, `© ${new Date().getFullYear()} Symbiosis · AI assessments for management education`)));
  document.title = isReg ? "Create account — Symbiosis" : "Sign in — Symbiosis";
}

// ---------- shared dashboard pieces ----------
const greeting = () => { const hr = new Date().getHours(); return hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening"; };
const stat = (ic, value, label, tone, href) => h(href ? "a" : "div", { class: "stat " + (tone || ""), href }, h("div", { class: "ico" }, icon(ic)), h("div", {}, h("b", {}, value), h("span", {}, label)));
const ring = p => h("div", { class: "ring " + cls(p), style: `--p:${Math.max(0, Math.min(100, p))}` }, h("i", {}, Math.round(p) + "%"));
const emptyState = (ic, title, hint) => h("div", { class: "empty" }, icon(ic, "ic"), h("div", {}, h("b", {}, title)), hint ? h("div", { class: "small" }, hint) : null);
const when = iso => { const d = new Date(iso) - Date.now(), m = Math.round(Math.abs(d) / 60000); const t = m < 60 ? `${m} min` : m < 2880 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`; return d > 0 ? `in ${t}` : `${t} ago`; };

// ---------- student dashboard ----------
async function viewDashboard() {
  const [list, tests, mast] = await Promise.all([GET("/api/assessments"), GET("/api/tests"), GET("/api/mastery")]);
  const graded = list.filter(a => a.status === "graded");
  const avg = graded.length ? Math.round(graded.reduce((s, a) => s + pct(a.total, a.max_total), 0) / graded.length) : null;
  const mastered = mast.reduce((s, m) => s + (m.counts.mastered || 0), 0), topics = mast.reduce((s, m) => s + m.topics, 0), due = mast.reduce((s, m) => s + m.due_count, 0);
  const upcoming = tests.filter(t => ["open", "in_progress", "upcoming"].includes(t.state)).length;
  setView(
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, `Hello, ${ME.name.split(" ")[0]}`), h("p", { class: "sub" }, `${greeting()} — ${list.length} assessment${list.length === 1 ? "" : "s"} taken${avg != null ? " · average " + avg + "%" : ""}`)),
      h("button", { onclick: () => (location.hash = "#/new") }, h("span", { class: "row", style: "gap:6px;flex-wrap:nowrap" }, icon("plus"), "Practice assessment"))),
    h("div", { class: "stats" }, stat("file", list.length, "Assessments taken"), stat("trend", avg == null ? "–" : avg + "%", "Average score", avg == null ? "" : avg >= 70 ? "ok" : avg >= 45 ? "warn" : "bad"),
      stat("target", topics ? `${mastered}/${topics}` : "–", "Topics mastered", "ok", "#/mastery"), stat("clock", due, due ? "Re-tests due" : "Re-tests due", due ? "warn" : "", "#/mastery")),
    mast.filter(m => m.due_count > 0).map(m => h("div", { class: "banner" }, icon("clock"), h("div", { class: "grow" }, h("b", {}, `${m.due_count} topic${m.due_count > 1 ? "s" : ""} due for a re-test in ${m.name}`), h("p", {}, "Short, timed, fresh questions in a different format — this is what turns a pass into mastery.")),
      h("a", { class: "btn", href: `#/mastery/${m.subject_id}` }, "Open my mastery map"))),
    h("div", { class: "cols" },
      h("div", {}, h("h2", { style: "margin-top:10px" }, "Scheduled tests"),
        h("div", { class: "card" }, tests.length ? tests.map(t => { const [lbl, cl] = stateLabel[t.state] || ["", ""], at = t.attempt;
          return h("div", { class: "listrow" }, h("div", { class: "grow" }, h("b", {}, t.title), h("div", { class: "muted small" }, `${t.subject} · ${fdt(t.opens_at)} → ${fdt(t.closes_at)} · ${t.duration_min} min · ${t.total_marks} marks${t.customised ? " · customised for your group" : ""}`)),
            h("span", { class: "pill " + cl }, lbl), at && at.status === "graded" ? h("b", {}, `${fmt(at.total)}/${fmt(at.max_total)} · ${at.band}`) : null,
            h("a", { class: "btn small", href: at ? `#/a/${at.id}` : `#/test/${t.id}` }, at ? (at.status === "graded" ? "View result" : "Continue") : t.state === "open" ? "Open test" : "Details")); })
          : emptyState("clipboard", "No scheduled tests", "Tests your faculty schedules will appear here."))),
      h("div", {}, h("h2", { style: "margin-top:10px" }, "Recent practice"),
        h("div", { class: "card" }, list.length ? list.slice(0, 8).map(a => h("div", { class: "listrow" }, a.status === "graded" ? ring(pct(a.total, a.max_total)) : h("span", { class: "pill " + pillFor(a.status) }, a.status.replace("_", " ")),
          h("div", { class: "grow" }, h("b", {}, a.subject), h("div", { class: "muted small" }, `${a.type_name} · ${a.difficulty}${a.status === "graded" ? " · " + a.band : ""}`)),
          h("a", { href: `#/a/${a.id}` }, a.status === "ready" ? "Continue" : "Open")))
          : emptyState("spark", "Nothing yet", "Pick a subject and a type to generate your first assessment.")),
        h("div", { class: "quick" }, h("a", { href: "#/new" }, icon("spark"), "Start practice"), h("a", { href: "#/mastery" }, icon("target"), "My mastery")))));
}

// ---------- faculty / admin overview ----------
async function viewOverview() {
  const isAdmin = ME.role === "admin";
  const [subs, attempts, schedules, oral, appeals, users] = await Promise.all([GET("/api/faculty/subjects"), GET("/api/faculty/attempts"), GET("/api/schedules"), GET("/api/oral?status=pending"), GET("/api/appeals?status=open"),
    isAdmin ? GET("/api/admin/users") : Promise.resolve(null)]);
  const flagged = attempts.filter(a => a.status === "graded" && a.flagged), gradedN = attempts.filter(a => a.status === "graded"), now = Date.now();
  const live = schedules.filter(s => s.status === "published" && new Date(s.opens_at) <= now && new Date(s.closes_at) >= now), soon = schedules.filter(s => s.status === "published" && new Date(s.opens_at) > now);
  const pending = oral.length + appeals.length; NAVCOUNT.n = pending; paintBadge();
  const attn = [];
  if (appeals.length) attn.push(["#/review", "inbox", `${appeals.length} open appeal${appeals.length > 1 ? "s" : ""}`, "Students are waiting for a decision"]);
  if (oral.length) attn.push(["#/review", "users", `${oral.length} oral check${oral.length > 1 ? "s" : ""} pending`, "Flagged or randomly sampled Verified attempts"]);
  if (flagged.length) attn.push(["#/faculty", "alert", `${flagged.length} attempt${flagged.length > 1 ? "s" : ""} with low-confidence marks`, "Worth a quick faculty check"]);
  live.forEach(s => attn.push([`#/tests/${s.id}`, "clock", `${s.title} is open`, `${s.started}/${s.eligible} started · closes ${when(s.closes_at)}`]));
  setView(
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, `${greeting()}, ${ME.name.split(" ")[0]}`), h("p", { class: "sub" }, isAdmin ? "Platform overview across all subjects." : `Overview of the ${subs.length} subject${subs.length === 1 ? "" : "s"} you teach.`))),
    h("div", { class: "stats" }, stat("book", subs.length, "Subjects", "", isAdmin ? "#/admin/subjects" : "#/faculty/subjects"), stat("file", gradedN.length, "Graded attempts", "", "#/faculty"),
      stat("inbox", pending, "Awaiting your review", pending ? "warn" : "ok", "#/review"), stat("clipboard", live.length, "Tests open now", live.length ? "ok" : "", "#/tests"),
      isAdmin ? stat("users", users.filter(u => u.role === "student").length, "Students", "", "#/admin/users") : stat("alert", flagged.length, "Low-confidence marks", flagged.length ? "warn" : "ok", "#/faculty")),
    h("div", { class: "quick" }, h("a", { href: "#/tests/new" }, icon("plus"), "Schedule a test"), h("a", { href: "#/bank" }, icon("layers"), "Question bank"), h("a", { href: "#/insights" }, icon("chart"), "Class insights"), h("a", { href: "#/quality" }, icon("shield"), "Quality & trust"),
      isAdmin ? h("a", { href: "#/admin/users" }, icon("users"), "Add users") : h("a", { href: "#/faculty/subjects" }, icon("upload"), "Upload syllabus")),
    h("div", { class: "cols" },
      h("div", {}, h("h2", { style: "margin-top:10px" }, "Recent attempts"), h("div", { class: "card" }, attempts.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Subject", "Status", "Score", ""].map(t => h("th", {}, t)))),
        h("tbody", {}, attempts.slice(0, 8).map(r => h("tr", {}, h("td", {}, r.student), h("td", {}, r.subject), h("td", {}, h("span", { class: "pill " + pillFor(r.status) }, r.status.replace("_", " "))),
          h("td", {}, r.total != null ? `${fmt(r.total)}/${fmt(r.max_total)}` : "–"), h("td", {}, h("a", { href: `#/faculty/a/${r.id}` }, "Review")))))) : emptyState("file", "No attempts yet", "Results appear here as students submit."),
        attempts.length > 8 ? h("div", { style: "margin-top:6px" }, h("a", { href: "#/faculty" }, "View all attempts →")) : null)),
      h("div", {}, h("h2", { style: "margin-top:10px" }, "Needs your attention"), h("div", { class: "card" }, attn.length ? attn.map(([href, ic, t, d]) => h("a", { class: "attn", href }, h("span", { class: "ico" }, icon(ic)), h("div", { class: "grow" }, h("b", {}, t), h("div", { class: "muted small" }, d)), icon("arrow")))
        : h("div", { class: "attn ok" }, h("span", { class: "ico" }, icon("check")), h("div", {}, h("b", {}, "You're all caught up"), h("div", { class: "muted small" }, "No appeals, oral checks or open tests need attention."))),
        soon.length ? [h("h3", {}, "Coming up"), soon.slice(0, 3).map(s => h("a", { class: "attn", href: `#/tests/${s.id}` }, h("span", { class: "ico" }, icon("clock")), h("div", { class: "grow" }, h("b", {}, s.title), h("div", { class: "muted small" }, `${s.subject} · opens ${when(s.opens_at)}`))))] : null))));
}
EXT.push([/^#\/?$/, () => viewOverview(), ["faculty", "admin"]]);
