import asyncio
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..assessment.compose import compose_assessment
from ..assessment.defence import current_item, grade_defence_item, item_deadline
from ..assessment.grader import effective_score, grade_assessment
from ..assessment.integrity import integrity_summary
from ..assessment.scheduler import begin_grading, spawn as _spawn
from ..assessment.types import (CHOICE_CONFIDENCE, CHOICE_REASON, NUMERIC, RANKING, SINGLE_CHOICE, TYPES, get_type)
from ..config import get_settings
from ..db import get_session
from ..deps import require
from ..models import (Answer, Assessment, AttemptEvent, DefenceItem, Grade, Question, QuestionReport, Subject, SyllabusTopic, TestSchedule, User, utcnow)
from .subjects import can_see_subject

router = APIRouter(prefix="/api", tags=["assessments"])
GRACE_SECONDS = 45


def spawn(coro) -> None:
    _spawn(coro)


class CreateIn(BaseModel):
    subject_id: int
    type_key: str
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")
    topic_ids: list[int] = []
    num_questions: int | None = Field(default=None, ge=1)
    time_limit_min: int | None = Field(default=None, ge=1, le=240)


def _own(session: Session, aid: int, user: User) -> Assessment:
    a = session.get(Assessment, aid)
    if not a or a.student_id != user.id:
        raise HTTPException(404, "Assessment not found")
    return a


def _deadline(a: Assessment):
    return a.started_at + timedelta(minutes=a.time_limit_min) if a.started_at and a.time_limit_min else None


def _summary(a: Assessment, subj: Subject | None, session: Session | None = None) -> dict:
    t = TYPES.get(a.type_key)
    out = {
        "id": a.id, "subject_id": a.subject_id, "subject": subj.name if subj else "", "type_key": a.type_key,
        "type_name": t.name if t else a.type_key, "difficulty": a.difficulty, "status": a.status, "title": a.title,
        "created_at": a.created_at.isoformat(), "total": a.total, "max_total": a.max_total, "band": a.band, "error": a.error,
        "num_questions": a.num_questions, "mode": a.mode, "schedule_id": a.schedule_id,
    }
    return out


@router.post("/assessments", status_code=201)
async def create_assessment(body: CreateIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    """Practice assessment (self-started, not counted). Scheduled tests are started via /api/tests/{id}/start."""
    s = get_settings()
    subj = session.get(Subject, body.subject_id)
    if not subj or not can_see_subject(user, subj, session):
        raise HTTPException(404, "Subject not found")
    try:
        atype = get_type(body.type_key)
    except KeyError:
        raise HTTPException(400, "Unknown or unavailable assessment type")
    if body.type_key in (subj.disabled_types or []):
        raise HTTPException(400, "This assessment type is not enabled for this subject")
    valid_topics = {t.id for t in session.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == subj.id)).all()}
    if any(t not in valid_topics for t in body.topic_ids):
        raise HTTPException(400, "Unknown topic selected")
    if not valid_topics and not subj.syllabus_text.strip():
        raise HTTPException(400, "This subject has no syllabus loaded yet. Ask your admin to add one.")
    since = utcnow() - timedelta(hours=24)
    recent = session.exec(select(Assessment).where(Assessment.student_id == user.id, Assessment.created_at >= since, Assessment.mode == "practice")).all()
    if len(recent) >= s.daily_generation_cap:
        raise HTTPException(429, f"Daily limit of {s.daily_generation_cap} practice assessments reached. Try again tomorrow.")
    n = min(body.num_questions or atype.default_count, s.max_questions)
    a = Assessment(student_id=user.id, subject_id=subj.id, type_key=atype.key, difficulty=body.difficulty, topic_ids=body.topic_ids,
                   num_questions=n, time_limit_min=body.time_limit_min, status="generating", mode="practice")
    session.add(a)
    session.commit()
    session.refresh(a)
    spawn(compose_assessment(a.id))
    return _summary(a, subj)


@router.get("/assessments")
def list_assessments(user: User = Depends(require("student")), session: Session = Depends(get_session)):
    rows = session.exec(select(Assessment).where(Assessment.student_id == user.id).order_by(Assessment.id.desc())).all()
    subs = {s.id: s for s in session.exec(select(Subject)).all()}
    return [_summary(a, subs.get(a.subject_id)) for a in rows]


@router.get("/assessments/{aid}")
def get_assessment(aid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    subj = session.get(Subject, a.subject_id)
    out = _summary(a, subj)
    out["instructions"] = a.instructions
    out["time_limit_min"] = a.time_limit_min
    out["lock_ui"] = bool((a.settings or {}).get("lock_ui"))
    out["defence_required"] = a.defence_required
    if a.status == "ready" and not a.started_at:
        a.started_at = utcnow()
        session.add(a)
        session.commit()
    dl = _deadline(a)
    out["started_at"] = a.started_at.isoformat() if a.started_at else None
    out["deadline"] = dl.isoformat() if dl else None
    out["server_now"] = utcnow().isoformat()
    if a.status in ("ready", "submitted", "defence_prep", "defence", "grading", "grading_failed", "graded"):
        qs = session.exec(select(Question).where(Question.assessment_id == aid).order_by(Question.position)).all()
        ans = {x.question_id: x.content for x in session.exec(select(Answer).where(Answer.question_id.in_([q.id for q in qs]))).all()}
        out["questions"] = [{"id": q.id, "position": q.position, "fmt": q.fmt, "prompt": q.prompt, "marks": q.marks, "topic": q.topic,
                             **q.public, "answer": ans.get(q.id, {})} for q in qs]  # note: no q.secret
    return out


class AnswersIn(BaseModel):
    answers: dict[int, dict]
    telemetry: dict[int, dict] = {}


def _clean_answer(q: Question, c: dict) -> dict:
    mx = get_settings().max_answer_chars
    s = lambda v, n=mx: str(v or "")[:n]  # noqa: E731
    ids = {o["id"] for o in q.public.get("options", [])}
    if q.fmt in (SINGLE_CHOICE, CHOICE_CONFIDENCE, CHOICE_REASON):
        choice = s(c.get("choice"), 5)
        out = {"choice": choice if choice in ids else ""}
        if q.fmt == CHOICE_CONFIDENCE:
            try:
                out["confidence"] = min(100, max(25, int(c.get("confidence") or 50)))
            except (TypeError, ValueError):
                out["confidence"] = 50
        if q.fmt == CHOICE_REASON:
            out["reason"] = s(c.get("reason"), 3000)
        return out
    if q.fmt == NUMERIC:
        return {"value": s(c.get("value"), 60), "working": s(c.get("working"))}
    if q.fmt == RANKING:
        item_ids = {i["id"] for i in q.public.get("items", [])}
        order = [x for x in (c.get("order") or []) if x in item_ids]
        return {"order": order if len(set(order)) == len(order) else [], "justification": s(c.get("justification"))}
    return {"text": s(c.get("text"))}


def _clean_telemetry(t: dict) -> dict:
    out = {}
    for k in ("typed", "max_insert", "paste_attempts", "active_ms", "keys"):
        try:
            out[k] = max(0, min(int(t.get(k, 0)), 10_000_000))
        except (TypeError, ValueError):
            out[k] = 0
    return out


@router.put("/assessments/{aid}/answers")
def save_answers(aid: int, body: AnswersIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    if a.status != "ready":
        raise HTTPException(409, "This assessment is no longer open for answers")
    dl = _deadline(a)
    if dl and utcnow() > dl + timedelta(seconds=GRACE_SECONDS):
        raise HTTPException(409, "Time is up")
    qs = {q.id: q for q in session.exec(select(Question).where(Question.assessment_id == aid)).all()}
    for qid, content in body.answers.items():
        q = qs.get(qid)
        if not q:
            continue
        cleaned = _clean_answer(q, content)
        row = session.exec(select(Answer).where(Answer.question_id == qid)).first()
        if row:
            row.content, row.updated_at = cleaned, utcnow()
        else:
            row = Answer(question_id=qid, content=cleaned)
        if qid in body.telemetry:
            new = _clean_telemetry(body.telemetry[qid])
            old = row.telemetry or {}
            row.telemetry = {k: max(new[k], int(old.get(k, 0))) for k in new}  # counters only grow
        session.add(row)
    session.commit()
    return {"ok": True}


class EventsIn(BaseModel):
    events: list[dict] = Field(max_length=60)


EVENT_KINDS = {"paste_blocked", "copy_blocked", "contextmenu_blocked", "key_blocked", "hidden", "visible", "blur", "focus"}


@router.post("/assessments/{aid}/events")
def log_events(aid: int, body: EventsIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    if a.status not in ("ready", "defence"):
        return {"ok": True}
    have = len(session.exec(select(AttemptEvent).where(AttemptEvent.assessment_id == aid)).all())
    for e in body.events[: max(0, 400 - have)]:
        kind = str(e.get("kind", ""))
        if kind in EVENT_KINDS:
            try:
                v = max(0, min(int(e.get("value", 0)), 86_400_000))
            except (TypeError, ValueError):
                v = 0
            session.add(AttemptEvent(assessment_id=aid, kind=kind, value=v, question_id=e.get("qid") if isinstance(e.get("qid"), int) else None))
    session.commit()
    return {"ok": True}


class SubmitIn(BaseModel):
    predicted_percent: float | None = Field(default=None, ge=0, le=100)  # the student's own forecast of their score


@router.post("/assessments/{aid}/submit")
async def submit(aid: int, body: SubmitIn | None = None, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    if a.status != "ready":
        raise HTTPException(409, "Already submitted or not ready")
    if body and body.predicted_percent is not None:
        a.predicted_percent = body.predicted_percent
    a.submitted_at = utcnow()
    begin_grading(a, session)
    return {"ok": True, "status": a.status}


@router.post("/assessments/{aid}/regrade")
async def retry_grading(aid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    if a.status != "grading_failed":
        raise HTTPException(409, "Nothing to retry")
    a.status, a.error = "grading", ""
    session.add(a)
    session.commit()
    spawn(grade_assessment(aid))
    return {"ok": True}


@router.post("/assessments/{aid}/retry-generation")
async def retry_generation(aid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    if a.status != "failed":
        raise HTTPException(409, "Nothing to retry")
    a.status, a.error = "generating", ""
    session.add(a)
    session.commit()
    spawn(compose_assessment(aid))
    return {"ok": True}


# ---------------- defence round ----------------
@router.get("/assessments/{aid}/defence")
def get_defence(aid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    items = session.exec(select(DefenceItem).where(DefenceItem.assessment_id == aid).order_by(DefenceItem.position)).all()
    out = {"status": a.status, "total": len(items), "answered": sum(1 for i in items if i.status != "pending"), "current": None}
    if a.status != "defence":
        return out
    it = current_item(session, aid)
    if it:
        if not it.presented_at:
            it.presented_at = utcnow()
            session.add(it)
            session.commit()
        q = session.get(Question, it.question_id)
        dl = item_deadline(it)
        out["current"] = {"id": it.id, "position": it.position, "prompt": it.prompt, "marks": it.marks, "seconds": it.seconds,
                          "seconds_left": max(0, int((dl - utcnow()).total_seconds())), "about": f"Question {q.position}: {q.prompt[:160]}"}
    return out


class DefenceAnswerIn(BaseModel):
    item_id: int
    text: str = Field(default="", max_length=6000)


@router.post("/assessments/{aid}/defence/answer")
async def answer_defence(aid: int, body: DefenceAnswerIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    it = session.get(DefenceItem, body.item_id)
    if a.status != "defence" or not it or it.assessment_id != aid or it.status != "pending" or not it.presented_at:
        raise HTTPException(409, "That follow-up is not open")
    cur = current_item(session, aid)
    if not cur or cur.id != it.id:
        raise HTTPException(409, "Answer the questions in order")
    now = utcnow()
    late = now > it.presented_at + timedelta(seconds=it.seconds + get_settings().defence_grace_seconds)
    it.answer, it.answered_at = ("" if late else body.text.strip()), now
    it.status = "timeout" if late else "answered"
    session.add(it)
    if current_item(session, aid) is None or all(i.id == it.id or i.status != "pending" for i in session.exec(select(DefenceItem).where(DefenceItem.assessment_id == aid)).all()):
        a.status = "grading"
        session.add(a)
    session.commit()
    spawn(grade_defence_item(it.id))
    return {"ok": True, "late": late}


# ---------------- results ----------------
def result_payload(session: Session, a: Assessment, include_student: bool = False, staff: bool = False) -> dict:
    subj = session.get(Subject, a.subject_id)
    out = _summary(a, subj)
    out["report"] = a.report
    out["submitted_at"] = a.submitted_at.isoformat() if a.submitted_at else None
    out["composition"] = a.composition
    out["predicted_percent"] = a.predicted_percent
    from ..assessment.uptake import uptake_view
    from ..models import UptakeLoop
    out["uptake"] = uptake_view(session.exec(select(UptakeLoop).where(UptakeLoop.assessment_id == a.id)).first())
    if a.schedule_id:
        sch = session.get(TestSchedule, a.schedule_id)
        out["schedule_title"] = sch.title if sch else ""
    qs = session.exec(select(Question).where(Question.assessment_id == a.id).order_by(Question.position)).all()
    ans = {x.question_id: x.content for x in session.exec(select(Answer).where(Answer.question_id.in_([q.id for q in qs]))).all()}
    grades = {g.question_id: g for g in session.exec(select(Grade).where(Grade.question_id.in_([q.id for q in qs]))).all()}
    if include_student:
        st = session.get(User, a.student_id)
        out["student"] = {"id": st.id, "name": st.name, "programme": st.programme, "year": st.year}
    items = []
    for q in qs:
        g = grades.get(q.id)
        sec = q.secret
        items.append({
            "id": q.id, "position": q.position, "fmt": q.fmt, "prompt": q.prompt, "marks": q.marks, "topic": q.topic, **q.public,
            "answer": ans.get(q.id, {}), "reported": q.reported, "source": q.source, "verified": q.verified,
            "reveal": {"answer_key": sec.get("answer_key", ""), "explanation": sec.get("explanation", ""),
                       "correct_option": sec.get("correct_option", ""), "correct_order": sec.get("correct_order", []),
                       "correct_value": sec.get("correct_value"), "rubric": sec.get("rubric", [])},
            "grade": None if not g else {
                "id": g.id, "score": effective_score(g), "ai_score": g.score, "max": g.max_score, "auto": g.auto, "flagged": g.flagged,
                "confidence": g.confidence, "detail": g.detail, "override_score": g.override_score, "override_comment": g.override_comment,
                "model": g.model, "provider": g.provider,
            },
        })
    out["questions"] = items
    d_items = session.exec(select(DefenceItem).where(DefenceItem.assessment_id == a.id).order_by(DefenceItem.position)).all()
    out["defence"] = [{"id": d.id, "position": d.position, "question_position": next((q.position for q in qs if q.id == d.question_id), None), "prompt": d.prompt,
                       "answer": d.answer, "score": d.score, "marks": d.marks, "status": d.status, "detail": d.detail, "looks_for": d.secret.get("looks_for", "")} for d in d_items]
    from ..models import OralCheck
    oc = session.exec(select(OralCheck).where(OralCheck.assessment_id == a.id, OralCheck.status == "done")).first()
    if oc:
        out["oral"] = {"outcome": oc.outcome, "from": oc.old_total, "to": oc.new_total, **({"notes": oc.notes} if staff else {})}
    if staff:
        out["integrity"] = integrity_summary(session, a)
    return out


@router.get("/assessments/{aid}/result")
def get_result(aid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = _own(session, aid, user)
    if a.status != "graded":
        raise HTTPException(409, f"Result not ready (status: {a.status})")
    return result_payload(session, a)


class ReportIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/questions/{qid}/report")
def report_question(qid: int, body: ReportIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    q = session.get(Question, qid)
    if not q:
        raise HTTPException(404, "Question not found")
    _own(session, q.assessment_id, user)
    session.add(QuestionReport(question_id=qid, user_id=user.id, reason=body.reason))
    q.reported = True
    session.add(q)
    if q.bank_item_id:
        from ..models import BankItem
        bi = session.get(BankItem, q.bank_item_id)
        if bi:
            bi.reports += 1
            session.add(bi)
    session.commit()
    return {"ok": True}
