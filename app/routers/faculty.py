from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..assessment.grader import compute_report, effective_score, grade_assessment
from ..db import get_session
from ..deps import require
from ..models import Answer, Assessment, DefenceItem, FacultyAssignment, Grade, Question, QuestionReport, Subject, User
from .assessments import result_payload, spawn
from .subjects import subject_out

router = APIRouter(prefix="/api/faculty", tags=["faculty"])
Staff = Depends(require("faculty", "admin"))


def my_subject_ids(user: User, session: Session) -> set[int]:
    if user.role == "admin":
        return {s.id for s in session.exec(select(Subject)).all()}
    return {a.subject_id for a in session.exec(select(FacultyAssignment).where(FacultyAssignment.faculty_id == user.id)).all()}


def _attempt(session: Session, user: User, aid: int) -> Assessment:
    a = session.get(Assessment, aid)
    if not a or a.subject_id not in my_subject_ids(user, session):
        raise HTTPException(404, "Attempt not found")
    return a


@router.get("/subjects")
def my_subjects(user: User = Staff, session: Session = Depends(get_session)):
    ids = my_subject_ids(user, session)
    return [subject_out(s, session, full=True) for s in session.exec(select(Subject).order_by(Subject.name)).all() if s.id in ids]


@router.get("/attempts")
def attempts(subject_id: int | None = None, flagged: bool = False, user: User = Staff, session: Session = Depends(get_session)):
    ids = my_subject_ids(user, session)
    if subject_id is not None:
        if subject_id not in ids:
            raise HTTPException(404, "Subject not found")
        ids = {subject_id}
    rows = session.exec(select(Assessment).where(Assessment.subject_id.in_(ids), Assessment.status.in_(["graded", "grading_failed", "submitted", "grading", "defence", "defence_prep"]))
                        .order_by(Assessment.id.desc()).limit(300)).all() if ids else []
    users = {u.id: u for u in session.exec(select(User)).all()}
    subs = {s.id: s for s in session.exec(select(Subject)).all()}
    out = []
    for a in rows:
        nflag = a.report.get("flagged", 0) if a.report else 0
        if flagged and not nflag:
            continue
        st = users.get(a.student_id)
        out.append({"id": a.id, "student": st.name if st else "?", "programme": st.programme if st else "", "year": st.year if st else None,
                    "subject": subs[a.subject_id].name, "type_key": a.type_key, "status": a.status, "total": a.total, "max_total": a.max_total,
                    "band": a.band, "flagged": nflag, "mode": a.mode, "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None})
    return out


@router.get("/attempts/{aid}")
def attempt_detail(aid: int, user: User = Staff, session: Session = Depends(get_session)):
    return result_payload(session, _attempt(session, user, aid), include_student=True, staff=True)


class OverrideIn(BaseModel):
    score: float | None = Field(default=None, ge=0)
    comment: str = Field(default="", max_length=2000)


@router.put("/grades/{gid}/override")
def override(gid: int, body: OverrideIn, user: User = Staff, session: Session = Depends(get_session)):
    g = session.get(Grade, gid)
    q = session.get(Question, g.question_id) if g else None
    a = session.get(Assessment, q.assessment_id) if q else None
    if not a or a.subject_id not in my_subject_ids(user, session):
        raise HTTPException(404, "Grade not found")
    if body.score is not None and body.score > q.marks:
        raise HTTPException(400, f"Score cannot exceed {q.marks}")
    g.override_score, g.override_comment, g.override_by = body.score, body.comment, user.id
    g.flagged = False if body.score is not None else g.flagged
    session.add(g)
    session.commit()
    from ..assessment.review import refresh_report  # refresh totals but keep the AI-written narrative
    refresh_report(session, a)
    return {"ok": True, "total": a.total, "band": a.band}


class RegradeIn(BaseModel):
    force: bool = False


@router.post("/attempts/{aid}/regrade")
async def regrade(aid: int, body: RegradeIn, user: User = Staff, session: Session = Depends(get_session)):
    a = _attempt(session, user, aid)
    if a.status not in ("graded", "grading_failed"):
        raise HTTPException(409, "Attempt is not in a gradable state")
    a.status, a.error = "grading", ""
    session.add(a)
    session.commit()
    spawn(grade_assessment(aid, force=body.force))
    return {"ok": True}


@router.get("/subjects/{sid}/analytics")
def analytics(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    if sid not in my_subject_ids(user, session):
        raise HTTPException(404, "Subject not found")
    assessments = session.exec(select(Assessment).where(Assessment.subject_id == sid, Assessment.status == "graded")).all()
    ids = [a.id for a in assessments]
    qs = session.exec(select(Question).where(Question.assessment_id.in_(ids))).all() if ids else []
    grades = {g.question_id: g for g in session.exec(select(Grade).where(Grade.question_id.in_([q.id for q in qs]))).all()} if qs else {}
    by_topic: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    by_type: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    hardest = []
    amap = {a.id: a for a in assessments}
    for q in qs:
        g = grades.get(q.id)
        if not g:
            continue
        sc = effective_score(g)
        by_topic[q.topic or "General"][0] += sc
        by_topic[q.topic or "General"][1] += q.marks
        by_type[amap[q.assessment_id].type_key][0] += sc
        by_type[amap[q.assessment_id].type_key][1] += q.marks
        hardest.append({"prompt": q.prompt[:140], "topic": q.topic, "type_key": amap[q.assessment_id].type_key, "percent": round(100 * sc / q.marks, 1), "reported": q.reported})
    pct = lambda v: round(100 * v[0] / v[1], 1) if v[1] else 0  # noqa: E731
    qids = [q.id for q in qs]
    reports = session.exec(select(QuestionReport).where(QuestionReport.question_id.in_(qids))).all() if qids else []
    return {
        "attempts": len(assessments),
        "average_percent": round(sum((a.report or {}).get("percent", 0) for a in assessments) / len(assessments), 1) if assessments else None,
        "by_topic": sorted([{"topic": k, "percent": pct(v), "marks": v[1]} for k, v in by_topic.items()], key=lambda x: x["percent"]),
        "by_type": sorted([{"type_key": k, "percent": pct(v)} for k, v in by_type.items()], key=lambda x: x["percent"]),
        "hardest_questions": sorted(hardest, key=lambda x: x["percent"])[:8],
        "question_reports": [{"question_id": r.question_id, "reason": r.reason, "prompt": next((q.prompt[:120] for q in qs if q.id == r.question_id), "")} for r in reports][:30],
    }
