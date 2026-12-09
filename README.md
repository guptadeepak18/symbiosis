# Symbiosis — AI assessments for MBA / PGDM students

Students pick a subject (syllabus loaded by the admin), an assessment type and a difficulty. The AI writes the assessment from the syllabus,
grades the answers against a hidden rubric, and gives critical, evidence-quoting feedback. Faculty review and override; admins manage everything.
Full design: [PLAN.md](PLAN.md).

## Scheduled tests (Phase A)

1. **Faculty → Tests → Schedule a test**: window, duration, total marks, difficulty, allowed assessment methods, units covered, follow-up settings, optional **per-group overrides** (e.g. extra time). Groups are managed under *Manage student groups*.
2. **Question bank** (faculty/admin): AI drafts questions, an independent verifier checks them, faculty edit/approve. Per subject × assessment type, faculty set what % of each test comes from the bank vs fresh AI questions; **admin can override**.
3. **Student** sees scheduled tests on the dashboard, opens one, picks an allowed method and starts the timer. Questions come from bank/AI/both (numerical questions get per-student numbers). Test mode disables copy, paste, cut, right-click, printing; tab switches and typing telemetry are recorded as flag-only signals.
4. After submitting, the student answers short **timed follow-ups about their own answers** (answer-then-defend); a big gap between written and defended performance is flagged.
5. Grading is automatic (two independent markers, a stronger model adjudicates disagreements); result and feedback show immediately.
6. Faculty see status, marks, feedback, Q&A, integrity flags on the dashboard and download **CSV / HTML (print to PDF) / JSON** per test or per attempt.

> The copy/paste lock is a deterrent only (a second device still works, but typing it out costs time under the clock) and it hurts screen-reader users; practice mode is left unlocked. Verification, dual grading and follow-ups add extra model calls per test — watch your subscription limits or API cost.

**Schema changes:** new tables/columns are added automatically at startup; for anything else use Alembic (`python -m app.migrate`, see Phase C).

## Run it

```powershell
cd D:\Applications\symbiosis
.venv\Scripts\python.exe -m app.seed          # optional: 5 sample subjects with syllabus (already done once)
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```
Open http://localhost:8000 . Admin login = `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env` (created on first start).
**Syllabus upload:** admin (*Subjects & syllabus* -> Edit) and assigned faculty (*My subjects* -> Syllabus / curriculum) can upload a PDF or Word (.docx) file, or a .txt. The text is extracted (Word tables included), the AI proposes units, and you review and press Save. Scanned/image-only PDFs, password-protected PDFs and old .doc files are rejected with a message; limit 10 MB / 60,000 characters. Saving keeps existing units (matched by title, then unit number) so outcomes, bank items and mastery stay linked.

Students self-register (programme + year). The admin creates faculty accounts under **Users** and assigns them to subjects under **Subjects & syllabus**.

Dependencies are in `pyproject.toml` (installed in `.venv`): `uv pip install --python .venv\Scripts\python.exe -e ".[dev]"`.

## Learning loop (Phase B)

- **Mastery map** (student → *My mastery*): per syllabus unit, derived from graded work. *Mastered* needs passes (>=70%) on different days (3+ days apart), in different assessment formats, at least one unassisted (timed Verified test or locked re-test), and the latest result still a pass.
- **Spaced re-tests**: due 3 → 7 → 21 days after each pass (2 days after a fail). A re-test is 4 fresh verified questions, a format the student hasn't used on those topics, 15 minutes, test-mode locked, max 3/day.
- **Predict your score**: a slider before every submit; results show forecast vs actual and the mastery page charts the calibration trend.
- **Feedback uptake**: after a result the student writes what they'll change, which unlocks a fresh re-try question on their weakest point (not marked towards the score). Improvement is shown to the student and faculty.
- **Class insights** (faculty/admin → *Class insights*): topic heat-map, AI-grouped misconception themes with the share of the batch counted from records, uptake stats, and students who may need help (per-student mastery map).
- Additive schema changes now apply automatically on startup (`add_missing_columns`); renames/drops still need a real migration tool.

## Rigour & operations (Phase C)

- **Blueprint** (faculty -> *Quality*): learning outcomes with Bloom level (AI can draft them from the syllabus; only approved ones count), coverage report, Bloom targets. Bank generation can target an outcome.
- **Course pack**: paste/upload text (.txt/.md/.csv); new questions are grounded in the most relevant documents and cite them.
- **Grader validation (gold set)**: faculty hand-mark real answers (blind); the AI marks the same answers; cleared only if QWK >= 0.75 and mean error <= 10% of marks. Clearance is tied to the prompt version and grading model. An admin can require clearance per subject/method (enforced on publish and test start; AI-marked prose types only). Gold runs use dual grading, so they cost real AI calls.
- **Item analysis**: difficulty, discrimination, dead distractors, student reports; bad items can be pulled to "review".
- **Review queue**: oral checks (flagged attempts + ~10% random sample of Verified results), appeals (7-day window, audit trail, decision overrides the mark), supervised-anchor gaps.
- **Supervised sessions**: tick "Supervised" on a test; students need the 6-digit access code. A gap of 20+ points between unsupervised and supervised results is flagged.
- **Migrations**: Alembic (`python -m app.migrate`). Set `AUTO_SCHEMA=false` in production to use it instead of startup auto-create.

## AI providers (`AI_PROVIDER` in `.env`, restart to switch)

| Value | What it uses |
|---|---|
| `cli` (default) | Your **Claude subscription** through the installed Claude Code CLI (`claude -p`). Must be logged in (`claude` once interactively). Good for development / personal use. |
| `anthropic` | Anthropic API — set `ANTHROPIC_API_KEY`. Models default to `claude-sonnet-5-5` / `claude-haiku-5-5`. |
| `openai` | Any OpenAI-compatible endpoint — set `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `MODEL_GENERATE`, `MODEL_GRADE`, `MODEL_FAST` (OpenAI, Gemini, Mistral, Groq, OpenRouter, Ollama… base URLs are listed in `app/ai/openai_provider.py`). |
| `fake` | Offline stub for demos and tests (no cost, canned content). |

**OpenRouter free models** (no cost, lower quality, rate-limited): see the block in [DEPLOY.md](DEPLOY.md#using-openrouter-free-models). A model setting can be a comma-separated list (`MODEL_GRADE=a:free,b:free`) and OpenRouter tries them in order. `ALLOW_LOW_TIER_MODELS=true` switches off the Sonnet-class floor, and the admin AI page then shows a warning.

`AI_FALLBACK_PROVIDER` retries a failed call on a second provider. Admin → **AI provider** has a connection test and usage log.

> A personal Claude subscription is meant for your own use. Before real cohorts use this, switch to `anthropic` (or another API provider) and check the vendor's terms.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q      # 68 tests, offline (fake provider)
```

## Deploy

See [DEPLOY.md](DEPLOY.md) for a step-by-step single-server EC2 install (nginx + systemd + SQLite, HTTPS, backups, updates). The `deploy/` folder holds the scripts and configs.

## Layout

```
app/ai/          provider abstraction: cli, anthropic, openai-compatible, fake  (+ JSON extraction, retry, usage log)
app/assessment/  types.py (17-type catalogue) · prompts.py · generator.py · compose.py (bank/AI mix) · verify.py · grader.py (dual marking) · defence.py · scheduler.py · integrity.py · mastery.py · uptake.py · insights.py · scoring.py (all mark arithmetic)
app/routers/     auth · subjects/syllabus · assessments · schedules · bank · exports · learning · faculty · admin
static/          dependency-free SPA (index.html, app.js, app2.js, app3.js, app4.js, app5.js, app.css; light/dark themes)
app/migrations/  Alembic baseline + env (python -m app.migrate)
tests/           unit + end-to-end API tests
```

## Not built yet
Multi-turn types (adaptive viva, role-play, adaptive mix), file/image answers, code execution sandbox, LMS/SSO, Postgres deployment guide.
