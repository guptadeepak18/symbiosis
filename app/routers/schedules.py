"""Faculty-scheduled tests: faculty define window, duration, marks, difficulty, allowed methods and per-group overrides;
students see them on their dashboard, pick a method, and the questions are built (bank / AI / mix)."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session, select

from ..assessment.compose import compose_assessment
from ..assessment.types import TYPES, get_type
from ..config import get_settings
from ..db import get_session
from ..deps import current_user, require
from ..models import Assessment, FacultyAssignment, GroupMember, StudentGroup, Subject, TestSchedule, User, utcnow
from .assessments import spawn
from .subjects import can_see_subject

router = APIRouter(prefix="/api", tags=["schedules"])
OVERRIDE_KEYS = ("duration_min", "total_marks", "difficulty", "num_questions", "opens_at", "closes_at")


def aware(d: datetime) -> datetime:
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def staff_subject(user: User, subject_id: int, session: Session) -> Subject:
    s = session.get(Subject, subject_id)
    if not s:
        raise HTTPException(404, "Subject not found")
    if user.role == "admin":
        return s
    if not session.exec(select(FacultyAssignment).where(FacultyAssignment.faculty_id == user.id, FacultyAssignment.subject_id == subject_id)).first():
        raise HTTPException(403, "You are not assigned to this subject")
    return s


class OverrideIn(BaseModel):
    group_id: int
    duration_min: int | None = Field(default=None, ge=5, le=480)
    total_marks: float | None = Field(default=None, ge=1, le=500)
    difficulty: str | None = Field(default=None, pattern="^(easy|medium|hard)$")
    num_questions: int | None = Field(default=None, ge=1, le=30)
    opens_at: datetime | None = None
    closes_at: datetime | None = None


class ScheduleIn(BaseModel):
    subject_id: int
    title: str = Field(min_length=3, max_length=150)
    instructions: str = Field(default="", max_length=3000)
    opens_at: datetime
    closes_at: datetime
    duration_min: int = Field(ge=5, le=480)
    total_marks: float = Field(ge=1, le=500)
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")
    num_questions: int | None = Field(default=None, ge=1, le=30)
    allowed_types: list[str] = Field(min_length=1)
    topic_ids: list[int] = []
    defence_weight_pct: int = Field(default=20, ge=0, le=40)
    defence_items: int = Field(default=2, ge=0, le=4)
    defence_seconds: int = Field(default=90, ge=30, le=300)
    audience_group_ids: list[int] = []
    overrides: list[OverrideIn] = []
    supervised: bool = False  # invigilated anchor session: students need the room's access code

    @field_validator("opens_at", "closes_at")
    @classmethod
    def _tz(cls, v):
        return aware(v)


def validate_schedule(body: ScheduleIn, subj: Subject, session: Session) -> None:
    if body.closes_at <= body.opens_at:
        raise HTTPException(400, "The closing time must be after the opening time")
    for k in body.allowed_types:
        try:
            get_type(k)
        except KeyError:
            raise HTTPException(400, f"Unknown or unavailable assessment type '{k}'")
        if k in (subj.disabled_types or []):
            raise HTTPException(400, f"'{k}' is disabled for this subject")
    gids = {g.id for g in session.exec(select(StudentGroup).where(StudentGroup.subject_id == subj.id)).all()}
    for g in body.audience_group_ids + [o.group_id for o in body.overrides]:
        if g not in gids:
            raise HTTPException(400, f"Group {g} does not belong to this subject")
    if body.defence_weight_pct > 0 and body.defence_items == 0:
        raise HTTPException(400, "Set at least one follow-up question or a 0% defence weight")


def _parse_dt(v):
    return aware(datetime.fromisoformat(v.replace("Z", "+00:00"))) if isinstance(v, str) else v


def apply_body(s: TestSchedule, body: ScheduleIn) -> None:
    d = body.model_dump()
    ov = []
    for o in body.overrides:
        row = {"group_id": o.group_id}
        for k in OVERRIDE_KEYS:
            v = getattr(o, k)
            if v is not None:
                row[k] = aware(v).isoformat() if isinstance(v, datetime) else v
        ov.append(row)
    d["overrides"] = ov
    for k, v in d.items():
        setattr(s, k, v)
    if s.supervised and not s.access_code:
        s.access_code = new_access_code()
    if not s.supervised:
        s.access_code = ""


def new_access_code() -> str:
    import secrets
    return f"{secrets.randbelow(10**6):06d}"


def effective(s: TestSchedule, group_ids: set[int]) -> dict:
    eff = {"duration_min": s.duration_min, "total_marks": s.total_marks, "difficulty": s.difficulty, "num_questions": s.num_questions,
           "opens_at": s.opens_at, "closes_at": s.closes_at, "customised": False}
    for ov in s.overrides or []:  # later overrides win
        if ov["group_id"] in group_ids:
            for k in OVERRIDE_KEYS:
                if ov.get(k) is not None:
                    eff[k] = _parse_dt(ov[k]) if k.endswith("_at") else ov[k]
                    eff["customised"] = True
    return eff


def student_group_ids(session: Session, student_id: int, subject_id: int) -> set[int]:
    return {m.group_id for m in session.exec(select(GroupMember).join(StudentGroup, GroupMember.group_id == StudentGroup.id)
                                               .where(GroupMember.student_id == student_id, StudentGroup.subject_id == subject_id)).all()}


def eligible(session: Session, s: TestSchedule, student: User, subj: Subject) -> bool:
    if not can_see_subject(student, subj, session):
        return False
    return not s.audience_group_ids or bool(student_group_ids(session, student.id, s.subject_id) & set(s.audience_group_ids))


def eligible_students(session: Session, s: TestSchedule, subj: Subject) -> list[User]:
    studs = session.exec(select(User).where(User.role == "student", User.active == True)).all()  # noqa: E712
    return [u for u in studs if eligible(session, s, u, subj)]


def schedule_out(s: TestSchedule, session: Session, counts: bool = True) -> dict:
    out = {"id": s.id, "subject_id": s.subject_id, "title": s.title, "instructions": s.instructions, "status": s.status,
           "opens_at": s.opens_at.isoformat(), "closes_at": s.closes_at.isoformat(), "duration_min": s.duration_min, "total_marks": s.total_marks,
           "difficulty": s.difficulty, "num_questions": s.num_questions, "allowed_types": s.allowed_types, "topic_ids": s.topic_ids,
           "defence_weight_pct": s.defence_weight_pct, "defence_items": s.defence_items, "defence_seconds": s.defence_seconds,
           "audience_group_ids": s.audience_group_ids, "overrides": s.overrides, "supervised": s.supervised, "access_code": s.access_code}
    if counts:
        att = session.exec(select(Assessment).where(Assessment.schedule_id == s.id)).all()
        subj = session.get(Subject, s.subject_id)
        out["subject"] = subj.name
        out["eligible"] = len(eligible_students(session, s, subj))
        out["started"] = len(att)
        out["submitted"] = sum(1 for a in att if a.status not in ("generating", "ready", "failed"))
        out["graded"] = sum(1 for a in att if a.status == "graded")
    return out


# ---------------- faculty / admin ----------------
@router.get("/schedules")
def list_schedules(subject_id: int | None = None, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    q = select(TestSchedule).order_by(TestSchedule.opens_at.desc())
    if subject_id:
        staff_subject(user, subject_id, session)
        q = q.where(TestSchedule.subject_id == subject_id)
    mine = {a.subject_id for a in session.exec(select(FacultyAssignment).where(FacultyAssignment.faculty_id == user.id)).all()}
    return [schedule_out(s, session) for s in session.exec(q).all() if user.role == "admin" or s.subject_id in mine]


@router.post("/schedules", status_code=201)
def create_schedule(body: ScheduleIn, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    subj = staff_subject(user, body.subject_id, session)
    validate_schedule(body, subj, session)
    s = TestSchedule(created_by=user.id, opens_at=body.opens_at, closes_at=body.closes_at, subject_id=body.subject_id, title=body.title,
                     duration_min=body.duration_min, total_marks=body.total_marks, allowed_types=[])
    apply_body(s, body)
    session.add(s)
    session.commit()
    session.refresh(s)
    return schedule_out(s, session)


def _get_for_staff(sid: int, user: User, session: Session) -> TestSchedule:
    s = session.get(TestSchedule, sid)
    if not s:
        raise HTTPException(404, "Schedule not found")
    staff_subject(user, s.subject_id, session)
    return s


@router.put("/schedules/{sid}")
def update_schedule(sid: int, body: ScheduleIn, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    if body.subject_id != s.subject_id:
        raise HTTPException(400, "A test cannot be moved to another subject")
    validate_schedule(body, session.get(Subject, s.subject_id), session)
    apply_body(s, body)  # attempts already started keep the settings they started with
    session.add(s)
    session.commit()
    return schedule_out(s, session)


@router.post("/schedules/{sid}/publish")
def publish(sid: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    from ..assessment.gold import gate_problems
    problems = gate_problems(session, s.subject_id, s.allowed_types)
    if problems:
        raise HTTPException(409, "These assessment methods are not cleared for scheduled tests: " + "; ".join(problems))
    s.status = "published"
    session.add(s)
    session.commit()
    return schedule_out(s, session)


@router.post("/schedules/{sid}/code")
def regenerate_code(sid: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    if not s.supervised:
        raise HTTPException(409, "Only supervised sessions have an access code")
    s.access_code = new_access_code()
    session.add(s)
    session.commit()
    return {"access_code": s.access_code}


@router.post("/schedules/{sid}/cancel")
def cancel(sid: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    s.status = "cancelled"
    session.add(s)
    session.commit()
    return schedule_out(s, session)


@router.delete("/schedules/{sid}")
def delete_schedule(sid: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    if s.status != "draft" or session.exec(select(Assessment).where(Assessment.schedule_id == sid)).first():
        raise HTTPException(409, "Only unused drafts can be deleted; cancel it instead")
    session.delete(s)
    session.commit()
    return {"ok": True}


@router.get("/schedules/{sid}/progress")
def progress(sid: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    from .exports import schedule_rows
    return {"schedule": schedule_out(s, session), "rows": schedule_rows(session, s)}


# ---------------- groups ----------------
class GroupIn(BaseModel):
    subject_id: int | None = None
    name: str = Field(min_length=1, max_length=80)
    student_ids: list[int] = []


def group_out(g: StudentGroup, session: Session) -> dict:
    members = session.exec(select(User).join(GroupMember, GroupMember.student_id == User.id).where(GroupMember.group_id == g.id)).all()
    return {"id": g.id, "subject_id": g.subject_id, "name": g.name, "members": [{"id": u.id, "name": u.name, "email": u.email} for u in members]}


def _set_members(g: StudentGroup, ids: list[int], session: Session):
    subj = session.get(Subject, g.subject_id)
    for m in session.exec(select(GroupMember).where(GroupMember.group_id == g.id)).all():
        session.delete(m)
    for uid in set(ids):
        u = session.get(User, uid)
        if u and u.role == "student" and can_see_subject(u, subj, session):
            session.add(GroupMember(group_id=g.id, student_id=uid))


@router.get("/groups")
def list_groups(subject_id: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    staff_subject(user, subject_id, session)
    return [group_out(g, session) for g in session.exec(select(StudentGroup).where(StudentGroup.subject_id == subject_id)).all()]


@router.post("/groups", status_code=201)
def create_group(body: GroupIn, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    if not body.subject_id:
        raise HTTPException(400, "subject_id required")
    staff_subject(user, body.subject_id, session)
    g = StudentGroup(subject_id=body.subject_id, name=body.name.strip(), created_by=user.id)
    session.add(g)
    session.commit()
    session.refresh(g)
    _set_members(g, body.student_ids, session)
    session.commit()
    return group_out(g, session)


@router.put("/groups/{gid}")
def update_group(gid: int, body: GroupIn, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    g = session.get(StudentGroup, gid)
    if not g:
        raise HTTPException(404, "Group not found")
    staff_subject(user, g.subject_id, session)
    g.name = body.name.strip()
    session.add(g)
    _set_members(g, body.student_ids, session)
    session.commit()
    return group_out(g, session)


@router.delete("/groups/{gid}")
def delete_group(gid: int, user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    g = session.get(StudentGroup, gid)
    if not g:
        raise HTTPException(404, "Group not found")
    staff_subject(user, g.subject_id, session)
    used = [s for s in session.exec(select(TestSchedule).where(TestSchedule.subject_id == g.subject_id)).all()
            if gid in (s.audience_group_ids or []) or any(o["group_id"] == gid for o in s.overrides or [])]
    if used:
        raise HTTPException(409, f"Group is used by the test '{used[0].title}'. Remove it there first.")
    for m in session.exec(select(GroupMember).where(GroupMember.group_id == gid)).all():
        session.delete(m)
    session.delete(g)
    session.commit()
    return {"ok": True}


@router.get("/students")
def list_students(subject_id: int, q: str = "", user: User = Depends(require("faculty", "admin")), session: Session = Depends(get_session)):
    subj = staff_subject(user, subject_id, session)
    ql = q.strip().lower()
    return [{"id": u.id, "name": u.name, "email": u.email, "programme": u.programme, "year": u.year}
            for u in session.exec(select(User).where(User.role == "student", User.active == True).order_by(User.name)).all()  # noqa: E712
            if can_see_subject(u, subj, session) and (not ql or ql in u.name.lower() or ql in u.email.lower())][:200]


# ---------------- student side ----------------
def _state(eff: dict, att: Assessment | None, status: str) -> str:
    now = utcnow()
    if att:
        return "completed" if att.status in ("graded",) else "in_progress"
    if status == "cancelled":
        return "cancelled"
    if now < eff["opens_at"]:
        return "upcoming"
    return "open" if now <= eff["closes_at"] else "closed"


def test_out(session: Session, s: TestSchedule, user: User, detail: bool = False) -> dict:
    subj = session.get(Subject, s.subject_id)
    eff = effective(s, student_group_ids(session, user.id, s.subject_id))
    att = session.exec(select(Assessment).where(Assessment.schedule_id == s.id, Assessment.student_id == user.id)).first()
    out = {"id": s.id, "title": s.title, "subject": subj.name, "subject_code": subj.code, "instructions": s.instructions,
           "opens_at": eff["opens_at"].isoformat(), "closes_at": eff["closes_at"].isoformat(), "duration_min": eff["duration_min"],
           "total_marks": eff["total_marks"], "difficulty": eff["difficulty"], "customised": eff["customised"], "state": _state(eff, att, s.status),
           "defence": s.defence_weight_pct > 0 and s.defence_items > 0, "defence_weight_pct": s.defence_weight_pct, "supervised": s.supervised,
           "attempt": None if not att else {"id": att.id, "status": att.status, "type_key": att.type_key, "total": att.total, "max_total": att.max_total, "band": att.band}}
    if detail:
        out["types"] = [TYPES[k].public() for k in s.allowed_types if k in TYPES and TYPES[k].available]
        out["defence_items"], out["defence_seconds"] = s.defence_items, s.defence_seconds
    return out


@router.get("/tests")
def my_tests(user: User = Depends(require("student")), session: Session = Depends(get_session)):
    out = []
    for s in session.exec(select(TestSchedule).where(TestSchedule.status.in_(["published", "cancelled"])).order_by(TestSchedule.opens_at.desc())).all():
        subj = session.get(Subject, s.subject_id)
        if eligible(session, s, user, subj):
            t = test_out(session, s, user)
            if s.status == "cancelled" and not t["attempt"]:
                continue
            out.append(t)
    return out


@router.get("/tests/{sid}")
def my_test(sid: int, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    s = session.get(TestSchedule, sid)
    if not s or s.status == "draft" or not eligible(session, s, user, session.get(Subject, s.subject_id)):
        raise HTTPException(404, "Test not found")
    return test_out(session, s, user, detail=True)


class StartIn(BaseModel):
    type_key: str
    access_code: str = ""


@router.post("/tests/{sid}/start", status_code=201)
async def start_test(sid: int, body: StartIn, user: User = Depends(require("student")), session: Session = Depends(get_session)):
    s = session.get(TestSchedule, sid)
    subj = session.get(Subject, s.subject_id) if s else None
    if not s or s.status != "published" or not eligible(session, s, user, subj):
        raise HTTPException(404, "Test not found")
    existing = session.exec(select(Assessment).where(Assessment.schedule_id == sid, Assessment.student_id == user.id)).first()
    if existing:
        raise HTTPException(409, f"You have already started this test (attempt {existing.id}).")
    eff = effective(s, student_group_ids(session, user.id, s.subject_id))
    now = utcnow()
    if now < eff["opens_at"]:
        raise HTTPException(409, "This test has not opened yet")
    if now > eff["closes_at"]:
        raise HTTPException(409, "This test is closed")
    if body.type_key not in s.allowed_types:
        raise HTTPException(400, "That assessment method is not offered for this test")
    if s.supervised and body.access_code.strip() != s.access_code:
        raise HTTPException(403, "This is a supervised session. Enter the access code shown by your invigilator.")
    atype = get_type(body.type_key)
    from ..assessment.gold import gate_problems
    if gate_problems(session, s.subject_id, [body.type_key]):
        raise HTTPException(409, "This assessment method is temporarily unavailable. Please choose another or tell your faculty.")
    n = min(eff["num_questions"] or atype.default_count, get_settings().max_questions)
    defence_on = s.defence_weight_pct > 0 and s.defence_items > 0
    a = Assessment(student_id=user.id, subject_id=s.subject_id, type_key=atype.key, difficulty=eff["difficulty"], topic_ids=s.topic_ids, num_questions=n,
                   time_limit_min=eff["duration_min"], status="generating", schedule_id=s.id, mode="verified", defence_required=defence_on, title=s.title,
                   instructions=s.instructions,
                   settings={"total_marks": eff["total_marks"], "defence_weight_pct": s.defence_weight_pct if defence_on else 0,
                             "defence_items": s.defence_items if defence_on else 0, "defence_seconds": s.defence_seconds, "lock_ui": True})
    session.add(a)
    session.commit()
    session.refresh(a)
    spawn(compose_assessment(a.id))
    return {"assessment_id": a.id}
