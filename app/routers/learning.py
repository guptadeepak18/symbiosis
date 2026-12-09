"""Phase B routes: mastery map + spaced re-tests, predict-your-score calibration, feedback uptake, faculty insights."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..ai.base import AIError
from ..assessment.compose import compose_assessment
from ..assessment.insights import build_digest, class_overview, uptake_stats
from ..assessment.mastery import calibration_trend, due_topic_ids, mastery_map, pick_retest_type
from ..assessment.scheduler import spawn
from ..assessment.types import get_type
from ..assessment.uptake import grade_uptake_retry, uptake_view
from ..db import get_session
from ..deps import require
from ..models import Assessment, MisconceptionDigest, Subject, SyllabusTopic, UptakeLoop, User, utcnow
from .subjects import can_see_subject

router = APIRouter(prefix="/api", tags=["learning"])
RETEST_MINUTES = 15
RETEST_QUESTIONS = 4
RETESTS_PER_DAY = 3


def _subject(session: Session, user: User, sid: int) -> Subject:
    s = session.get(Subject, sid)
    if not s or not can_see_subject(user, s, session):
        raise HTTPException(404, "Subject not found")
    return s


# ---------------- student: mastery + re-tests ----------------
@router.get("/mastery")
def mastery_overview(user: User = Depends(require("student")), session: Session = Depends(get_session)):
    out = []
    for s in session.exec(select(Subject).order_by(Subject.name)).all():
        if not can_see_subject(user, s, session):
            continue
        m = mastery_map(session, user.id, s.id)
        if not m["topics"]:
            continue
        out.append({"subject_id": s.id, "code": s.code, "name": s.name, "counts": m["counts"], "due_count": m["due_count"], "topics": len(m["topics"])})
    return out


@router.get("/mastery/{sid}")
def mastery_detail(sid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    s = _subject(session, user, sid)
    m = mastery_map(session, user.id, sid)
    m.update(subject=s.name, code=s.code, calibration=calibration_trend(session, user.id, sid))
    return m


class RetestIn(BaseModel):
    topic_ids: list[int] = []


@router.post("/mastery/{sid}/retest", status_code=201)
async def start_retest(sid: int, body: RetestIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    """A short, locked, timed re-test on due topics with FRESH questions and a different format where possible."""
    s = _subject(session, user, sid)
    m = mastery_map(session, user.id, sid)
    valid = {t["topic_id"] for t in m["topics"]}
    if any(t not in valid for t in body.topic_ids):
        raise HTTPException(400, "Unknown topic")
    ids = body.topic_ids or due_topic_ids(m)
    if not ids:
        nxt = sorted(t["due_at"] for t in m["topics"] if t["due_at"])
        raise HTTPException(409, "Nothing is due for a re-test yet." + (f" Next one is due {nxt[0][:10]}." if nxt else " Take an assessment first."))
    since = utcnow() - timedelta(hours=24)
    if len(session.exec(select(Assessment).where(Assessment.student_id == user.id, Assessment.mode == "retest", Assessment.created_at >= since)).all()) >= RETESTS_PER_DAY:
        raise HTTPException(429, f"Daily limit of {RETESTS_PER_DAY} re-tests reached.")
    if session.exec(select(Assessment).where(Assessment.student_id == user.id, Assessment.mode == "retest", Assessment.status.in_(("generating", "ready")))).first():
        raise HTTPException(409, "Finish your open re-test first.")
    type_key = pick_retest_type(session, s, user.id, ids)
    atype = get_type(type_key)
    titles = ", ".join(t["title"] for t in m["topics"] if t["topic_id"] in ids)
    a = Assessment(student_id=user.id, subject_id=sid, type_key=type_key, difficulty="medium", topic_ids=ids, num_questions=min(RETEST_QUESTIONS, atype.default_count if atype.default_count > 1 else RETEST_QUESTIONS),
                   time_limit_min=RETEST_MINUTES, status="generating", mode="retest", title=f"Re-test: {titles}"[:140], settings={"lock_ui": True, "retest": True})
    session.add(a)
    session.commit()
    session.refresh(a)
    spawn(compose_assessment(a.id))
    return {"id": a.id, "type_key": type_key, "type_name": atype.name, "topic_ids": ids, "minutes": RETEST_MINUTES}


@router.get("/calibration")
def calibration(subject_id: int | None = None, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    return calibration_trend(session, user.id, subject_id)


# ---------------- student: feedback uptake ----------------
def _loop(session: Session, aid: int, user: User) -> tuple[Assessment, UptakeLoop | None]:
    a = session.get(Assessment, aid)
    if not a or a.student_id != user.id:
        raise HTTPException(404, "Assessment not found")
    return a, session.exec(select(UptakeLoop).where(UptakeLoop.assessment_id == aid)).first()


@router.get("/assessments/{aid}/uptake")
def get_uptake(aid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a, lp = _loop(session, aid, user)
    if a.status != "graded":
        raise HTTPException(409, "Result not ready")
    return uptake_view(lp) or {"status": "preparing"}


class PlanIn(BaseModel):
    plan_text: str = Field(min_length=10, max_length=1500)


@router.post("/assessments/{aid}/uptake/plan")
def save_plan(aid: int, body: PlanIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    _, lp = _loop(session, aid, user)
    if not lp or lp.status not in ("ready", "failed", "plan_saved"):
        raise HTTPException(409, "Nothing to plan yet")
    if len(body.plan_text.split()) < 6:
        raise HTTPException(422, "Write a sentence or two: what specifically will you do differently?")
    lp.plan_text, lp.plan_at = body.plan_text.strip(), utcnow()
    if lp.status == "ready":
        lp.status = "plan_saved"
    session.add(lp)
    session.commit()
    return uptake_view(lp)


class RetryIn(BaseModel):
    answer: str = Field(min_length=1, max_length=2500)


@router.post("/assessments/{aid}/uptake/retry")
async def submit_retry(aid: int, body: RetryIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    _, lp = _loop(session, aid, user)
    if not lp or lp.status != "plan_saved" or not lp.retry:
        raise HTTPException(409, "Write your plan first, then re-try the question")
    lp.retry_answer, lp.status, lp.retry_detail = body.answer.strip(), "grading", {}
    session.add(lp)
    session.commit()
    spawn(grade_uptake_retry(lp.id))
    return {"ok": True, "status": "grading"}


# ---------------- faculty / admin: insights ----------------
def _digest_out(d: MisconceptionDigest | None) -> dict | None:
    return None if not d else {"themes": d.themes, "n_students": d.n_students, "n_evidence": d.n_evidence, "generated_at": d.created_at.isoformat()}


@router.get("/insights/{sid}")
def insights(sid: int, schedule_id: int | None = None, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _subject(session, user, sid)
    d = session.exec(select(MisconceptionDigest).where(MisconceptionDigest.subject_id == sid, MisconceptionDigest.schedule_id == schedule_id).order_by(MisconceptionDigest.id.desc())).first()
    return {"subject": s.name, "code": s.code, **class_overview(session, sid, schedule_id), "uptake": uptake_stats(session, sid, schedule_id), "digest": _digest_out(d)}


@router.post("/insights/{sid}/digest")
async def refresh_digest(sid: int, schedule_id: int | None = None, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    _subject(session, user, sid)
    try:
        d = await build_digest(session, sid, schedule_id, force=True)
    except AIError as e:
        raise HTTPException(502, f"Could not analyse the batch right now: {e}")
    return _digest_out(d)


@router.get("/insights/{sid}/students/{student_id}")
def student_mastery(sid: int, student_id: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _subject(session, user, sid)
    st = session.get(User, student_id)
    if not st or st.role != "student":
        raise HTTPException(404, "Student not found")
    m = mastery_map(session, student_id, sid)
    m.update(subject=s.name, student={"id": st.id, "name": st.name, "programme": st.programme, "year": st.year}, calibration=calibration_trend(session, student_id, sid))
    return m
