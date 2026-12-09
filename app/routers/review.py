"""Human review: oral-check queue, supervised-anchor gaps, and student appeals."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..assessment.review import anchor_gaps, complete_oral, enqueue_oral, refresh_report
from ..config import get_settings
from ..db import get_session
from ..deps import require
from ..models import Answer, Appeal, Assessment, Grade, OralCheck, Question, User, utcnow
from .faculty import my_subject_ids
from .schedules import staff_subject

router = APIRouter(prefix="/api", tags=["review"])
Staff = Depends(require("faculty", "admin"))
MAX_APPEALS_PER_ATTEMPT = 5


# ---------------- oral-check queue ----------------
def _oral_out(session: Session, oc: OralCheck) -> dict:
    a = session.get(Assessment, oc.assessment_id)
    st = session.get(User, oc.student_id)
    return {"id": oc.id, "assessment_id": oc.assessment_id, "student": {"id": st.id, "name": st.name, "programme": st.programme, "year": st.year}, "title": a.title if a else "",
            "type_key": a.type_key if a else "", "percent": (a.report or {}).get("percent") if a else None, "reasons": oc.reasons, "status": oc.status, "outcome": oc.outcome,
            "notes": oc.notes, "old_total": oc.old_total, "new_total": oc.new_total, "created_at": oc.created_at.isoformat(), "done_at": oc.done_at.isoformat() if oc.done_at else None}


@router.get("/oral")
def oral_queue(subject_id: int | None = None, status: str = "pending", user: User = Staff, session: Session = Depends(get_session)):
    mine = my_subject_ids(user, session)
    q = select(OralCheck).where(OralCheck.subject_id.in_(mine or [0]))
    if subject_id:
        staff_subject(user, subject_id, session)
        q = q.where(OralCheck.subject_id == subject_id)
    if status in ("pending", "done"):
        q = q.where(OralCheck.status == status)
    return [_oral_out(session, oc) for oc in session.exec(q.order_by(OralCheck.id.desc()).limit(200)).all()]


class OralAddIn(BaseModel):
    assessment_id: int
    reason: str = Field(default="Added by faculty", min_length=3, max_length=200)


@router.post("/oral", status_code=201)
def oral_add(body: OralAddIn, user: User = Staff, session: Session = Depends(get_session)):
    a = session.get(Assessment, body.assessment_id)
    if not a or a.status != "graded":
        raise HTTPException(404, "Graded attempt not found")
    staff_subject(user, a.subject_id, session)
    oc = enqueue_oral(session, a, extra_reason=body.reason)
    session.commit()
    session.refresh(oc)
    return _oral_out(session, oc)


class OralDoneIn(BaseModel):
    outcome: str = Field(pattern="^(confirmed|adjusted|concern)$")
    notes: str = Field(default="", max_length=2000)
    adjusted_percent: float | None = Field(default=None, ge=0, le=100)


@router.post("/oral/{oid}/complete")
def oral_complete(oid: int, body: OralDoneIn, user: User = Staff, session: Session = Depends(get_session)):
    oc = session.get(OralCheck, oid)
    if not oc:
        raise HTTPException(404, "Not found")
    staff_subject(user, oc.subject_id, session)
    if oc.status == "done":
        raise HTTPException(409, "Already completed")
    if body.outcome == "adjusted" and body.adjusted_percent is None:
        raise HTTPException(422, "Give the adjusted percentage")
    if body.outcome == "concern" and len(body.notes.strip()) < 5:
        raise HTTPException(422, "Record what concerned you so the next step is clear")
    return _oral_out(session, complete_oral(session, oc, user, body.outcome, body.notes, body.adjusted_percent))


@router.get("/anchor/{sid}")
def anchor(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    return {"threshold_pp": get_settings().anchor_gap_pp, "rows": anchor_gaps(session, sid)}


# ---------------- appeals ----------------
def _grading_time(session: Session, a: Assessment):
    qs = session.exec(select(Question.id).where(Question.assessment_id == a.id)).all()
    times = [g.graded_at for g in session.exec(select(Grade).where(Grade.question_id.in_(list(qs) or [0]))).all()]
    return max(times) if times else (a.submitted_at or a.created_at)


class AppealIn(BaseModel):
    question_id: int | None = None
    reason: str = Field(min_length=10, max_length=1500)


def _appeal_out(session: Session, ap: Appeal, staff: bool = False) -> dict:
    q = session.get(Question, ap.question_id) if ap.question_id else None
    a = session.get(Assessment, ap.assessment_id)
    out = {"id": ap.id, "assessment_id": ap.assessment_id, "title": a.title if a else "", "question_id": ap.question_id, "question_position": q.position if q else None,
           "question_prompt": q.prompt[:200] if q else "", "reason": ap.reason, "status": ap.status, "response": ap.response, "old_score": ap.old_score, "new_score": ap.new_score,
           "created_at": ap.created_at.isoformat(), "decided_at": ap.decided_at.isoformat() if ap.decided_at else None}
    if staff:
        st = session.get(User, ap.student_id)
        out["student"] = {"id": st.id, "name": st.name}
        out["marks"] = q.marks if q else None
    return out


@router.post("/assessments/{aid}/appeals", status_code=201)
def appeal(aid: int, body: AppealIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    a = session.get(Assessment, aid)
    if not a or a.student_id != user.id:
        raise HTTPException(404, "Assessment not found")
    if a.status != "graded":
        raise HTTPException(409, "You can appeal once your result is ready")
    days = get_settings().appeal_days
    if utcnow() > _grading_time(session, a) + timedelta(days=days):
        raise HTTPException(409, f"The appeal window ({days} days after results) has closed")
    old = None
    if body.question_id is not None:
        q = session.get(Question, body.question_id)
        if not q or q.assessment_id != aid:
            raise HTTPException(404, "Question not found")
        g = session.exec(select(Grade).where(Grade.question_id == q.id)).first()
        old = (g.override_score if g and g.override_score is not None else g.score) if g else None
    mine = session.exec(select(Appeal).where(Appeal.assessment_id == aid)).all()
    if len(mine) >= MAX_APPEALS_PER_ATTEMPT:
        raise HTTPException(409, "You have reached the appeal limit for this attempt")
    if any(x.question_id == body.question_id and x.status == "open" for x in mine):
        raise HTTPException(409, "You already have an open appeal for this")
    ap = Appeal(assessment_id=aid, question_id=body.question_id, student_id=user.id, subject_id=a.subject_id, reason=body.reason.strip(), old_score=old)
    session.add(ap)
    session.commit()
    session.refresh(ap)
    return _appeal_out(session, ap)


@router.get("/appeals")
def list_appeals(subject_id: int | None = None, status: str | None = None, user: User = Depends(require("student", "faculty", "admin")), session: Session = Depends(get_session)):
    if user.role == "student":
        rows = session.exec(select(Appeal).where(Appeal.student_id == user.id).order_by(Appeal.id.desc())).all()
        return [_appeal_out(session, r) for r in rows]
    q = select(Appeal).where(Appeal.subject_id.in_(my_subject_ids(user, session) or [0]))
    if subject_id:
        staff_subject(user, subject_id, session)
        q = q.where(Appeal.subject_id == subject_id)
    if status:
        q = q.where(Appeal.status == status)
    return [_appeal_out(session, r, staff=True) for r in session.exec(q.order_by(Appeal.id.desc()).limit(200)).all()]


@router.get("/appeals/{apid}")
def appeal_audit(apid: int, user: User = Staff, session: Session = Depends(get_session)):
    """Everything needed to decide: the question, the answer, the mark, and the full grading audit trail (prompt version, model, both markers, raw output)."""
    ap = session.get(Appeal, apid)
    if not ap:
        raise HTTPException(404, "Appeal not found")
    staff_subject(user, ap.subject_id, session)
    out = _appeal_out(session, ap, staff=True)
    if ap.question_id:
        q = session.get(Question, ap.question_id)
        g = session.exec(select(Grade).where(Grade.question_id == q.id)).first()
        ans = session.exec(select(Answer).where(Answer.question_id == q.id)).first()
        out["audit"] = {"prompt": q.prompt, "exhibit": q.public.get("exhibit", ""), "answer": ans.content if ans else {}, "answer_key": q.secret.get("answer_key", ""), "rubric": q.secret.get("rubric", []),
                        "grade": None if not g else {"id": g.id, "score": g.score, "override_score": g.override_score, "max": g.max_score, "confidence": g.confidence, "auto": g.auto, "model": g.model,
                                                     "provider": g.provider, "prompt_version": g.prompt_version, "detail": g.detail, "raw_response": g.raw_response[:6000]}}
    return out


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(upheld|partial|rejected)$")
    response: str = Field(min_length=5, max_length=2000)
    new_score: float | None = Field(default=None, ge=0)


@router.post("/appeals/{apid}/decide")
def decide(apid: int, body: DecideIn, user: User = Staff, session: Session = Depends(get_session)):
    ap = session.get(Appeal, apid)
    if not ap:
        raise HTTPException(404, "Appeal not found")
    staff_subject(user, ap.subject_id, session)
    if ap.status != "open":
        raise HTTPException(409, "Already decided")
    if body.decision in ("upheld", "partial") and ap.question_id:
        q = session.get(Question, ap.question_id)
        if body.new_score is None:
            raise HTTPException(422, "Give the corrected mark for this question")
        if body.new_score > q.marks:
            raise HTTPException(422, f"Score cannot exceed {q.marks}")
        g = session.exec(select(Grade).where(Grade.question_id == q.id)).first()
        g.override_score, g.override_comment, g.override_by, g.flagged = body.new_score, f"Appeal: {body.response.strip()}"[:500], user.id, False
        session.add(g)
        session.commit()
        refresh_report(session, session.get(Assessment, ap.assessment_id))
        ap.new_score = body.new_score
    ap.status, ap.response, ap.decided_by, ap.decided_at = body.decision, body.response.strip(), user.id, utcnow()
    session.add(ap)
    session.commit()
    return _appeal_out(session, ap, staff=True)
