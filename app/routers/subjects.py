from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..ai.base import AIError
from ..ai.service import ask_json
from ..assessment.docextract import MAX_BYTES, ExtractError, extract_text
from ..assessment.prompts import PARSE_SYSTEM
from ..assessment.schemas import ParsedSyllabus
from ..assessment.types import TYPES
from ..db import get_session
from ..deps import current_user, require
from ..models import FacultyAssignment, LearningOutcome, Subject, SyllabusTopic, User

router = APIRouter(prefix="/api", tags=["subjects"])


def can_see_subject(user: User, s: Subject, session: Session) -> bool:
    if user.role == "admin":
        return True
    if user.role == "faculty":
        return session.exec(select(FacultyAssignment).where(FacultyAssignment.faculty_id == user.id, FacultyAssignment.subject_id == s.id)).first() is not None
    return bool(s.active and (s.programme in (None, "", user.programme)) and (s.year in (None, user.year)))


def subject_out(s: Subject, session: Session, full: bool = False) -> dict:
    topics = session.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == s.id).order_by(SyllabusTopic.unit_no, SyllabusTopic.id)).all()
    faculty = session.exec(select(User).join(FacultyAssignment, FacultyAssignment.faculty_id == User.id).where(FacultyAssignment.subject_id == s.id)).all()
    out = {
        "id": s.id, "code": s.code, "name": s.name, "programme": s.programme, "year": s.year, "description": s.description,
        "active": s.active, "disabled_types": s.disabled_types or [],
        "topics": [{"id": t.id, "unit_no": t.unit_no, "title": t.title, "content": t.content, "outcomes": t.outcomes} for t in topics],
        "faculty": [{"id": f.id, "name": f.name} for f in faculty],
    }
    if full:
        out["syllabus_text"] = s.syllabus_text
        out["faculty_guidance"] = s.faculty_guidance
    return out


@router.get("/types")
def list_types(_: User = Depends(current_user)):
    return [t.public() for t in TYPES.values()]


@router.get("/subjects")
def list_subjects(user: User = Depends(current_user), session: Session = Depends(get_session)):
    subs = session.exec(select(Subject).order_by(Subject.name)).all()
    return [subject_out(s, session, full=user.role in ("admin", "faculty")) for s in subs if can_see_subject(user, s, session)]


class SubjectIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=2, max_length=150)
    programme: str | None = Field(default=None, pattern="^(MBA|PGDM)$")
    year: int | None = Field(default=None, ge=1, le=2)
    description: str = ""
    active: bool = True
    disabled_types: list[str] = []


@router.post("/subjects")
def create_subject(body: SubjectIn, _: User = Depends(require("admin")), session: Session = Depends(get_session)):
    if session.exec(select(Subject).where(Subject.code == body.code)).first():
        raise HTTPException(409, "Subject code already exists")
    s = Subject(**body.model_dump())
    session.add(s)
    session.commit()
    session.refresh(s)
    return subject_out(s, session, full=True)


@router.put("/subjects/{sid}")
def update_subject(sid: int, body: SubjectIn, _: User = Depends(require("admin")), session: Session = Depends(get_session)):
    s = session.get(Subject, sid)
    if not s:
        raise HTTPException(404, "Subject not found")
    clash = session.exec(select(Subject).where(Subject.code == body.code, Subject.id != sid)).first()
    if clash:
        raise HTTPException(409, "Subject code already exists")
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    session.add(s)
    session.commit()
    return subject_out(s, session, full=True)


class GuidanceIn(BaseModel):
    faculty_guidance: str = Field(max_length=4000)


@router.put("/subjects/{sid}/guidance")
def set_guidance(sid: int, body: GuidanceIn, user: User = Depends(require("admin", "faculty")), session: Session = Depends(get_session)):
    s = session.get(Subject, sid)
    if not s or not can_see_subject(user, s, session):
        raise HTTPException(404, "Subject not found")
    s.faculty_guidance = body.faculty_guidance
    session.add(s)
    session.commit()
    return {"ok": True}


class TopicIn(BaseModel):
    unit_no: int = 1
    title: str = Field(min_length=1, max_length=200)
    content: str = ""
    outcomes: str = ""


class SyllabusIn(BaseModel):
    syllabus_text: str = Field(default="", max_length=60000)
    topics: list[TopicIn] = Field(default_factory=list, max_length=80)


def editable_subject(sid: int, user: User, session: Session) -> Subject:
    """Admins edit any syllabus; faculty only the subjects they are assigned to."""
    s = session.get(Subject, sid)
    if not s or not can_see_subject(user, s, session):
        raise HTTPException(404, "Subject not found")
    return s


@router.put("/subjects/{sid}/syllabus")
def set_syllabus(sid: int, body: SyllabusIn, user: User = Depends(require("admin", "faculty")), session: Session = Depends(get_session)):
    """Replace the syllabus (raw text + structured topics). Existing topic ids change, so past assessments keep their own copies of topic names."""
    s = editable_subject(sid, user, session)
    # Merge rather than wipe: a unit that survives (same title, else same unit number) keeps its id, so learning outcomes,
    # bank items, schedules and mastery that point at it stay valid. Only units that really disappeared are deleted.
    old = list(session.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == sid)).all())
    by_title = {}
    for o in old:
        by_title.setdefault(o.title.strip().lower(), o)
    used: set[int] = set()
    pending = []
    for t in body.topics:
        m = by_title.get(t.title.strip().lower())
        if m and m.id not in used:
            used.add(m.id)
            for k, v in t.model_dump().items():
                setattr(m, k, v)
            session.add(m)
        else:
            pending.append(t)
    by_no = {o.unit_no: o for o in old if o.id not in used}
    for t in pending:
        m = by_no.pop(t.unit_no, None)
        if m:
            used.add(m.id)
            for k, v in t.model_dump().items():
                setattr(m, k, v)
            session.add(m)
        else:
            session.add(SyllabusTopic(subject_id=sid, **t.model_dump()))
    gone = [o.id for o in old if o.id not in used]
    if gone:
        for lo in session.exec(select(LearningOutcome).where(LearningOutcome.topic_id.in_(gone))).all():
            lo.topic_id = None
            session.add(lo)
        session.flush()
        for o in old:
            if o.id in gone:
                session.delete(o)
    s.syllabus_text = body.syllabus_text
    session.add(s)
    session.commit()
    return subject_out(s, session, full=True)


class ParseIn(BaseModel):
    text: str = Field(min_length=20, max_length=60000)


@router.post("/subjects/syllabus/parse")
async def parse_syllabus(body: ParseIn, _: User = Depends(require("admin", "faculty"))):
    """Ask the AI to split raw syllabus text into units. Returns a proposal - nothing is saved until the admin saves it."""
    try:
        parsed, _res = await ask_json(task="parse_syllabus", system=PARSE_SYSTEM, prompt="RAW SYLLABUS:\n" + body.text, schema=ParsedSyllabus,
                                      purpose="fast", max_tokens=8000, meta={"text": body.text})
    except AIError as e:
        raise HTTPException(502, f"AI could not structure the syllabus: {e}")
    return {"topics": [t.model_dump() for t in parsed.topics]}


@router.post("/subjects/{sid}/syllabus/upload")
async def upload_syllabus(sid: int, file: UploadFile = File(...), user: User = Depends(require("admin", "faculty")), session: Session = Depends(get_session)):
    """Read a PDF / Word / text file and propose units from it. Nothing is saved: the caller reviews the units, then saves via PUT /syllabus."""
    editable_subject(sid, user, session)
    data = await file.read(MAX_BYTES + 1)
    try:
        text, truncated = await run_in_threadpool(extract_text, file.filename or "", data)
    except ExtractError as e:
        raise HTTPException(422, str(e))
    try:
        parsed, _res = await ask_json(task="parse_syllabus", system=PARSE_SYSTEM, prompt="RAW SYLLABUS:\n" + text, schema=ParsedSyllabus,
                                      purpose="fast", max_tokens=8000, meta={"text": text})
        topics = [t.model_dump() for t in parsed.topics]
        note = ""
    except AIError as e:  # the text is still useful: let the user add units by hand
        topics, note = [], f"The text was read but the AI could not split it into units ({e}). You can retry with 'Structure with AI' or add units by hand."
    return {"filename": file.filename, "chars": len(text), "truncated": truncated, "text": text, "topics": topics, "note": note}


class AssignIn(BaseModel):
    faculty_id: int


@router.post("/subjects/{sid}/faculty")
def assign_faculty(sid: int, body: AssignIn, _: User = Depends(require("admin")), session: Session = Depends(get_session)):
    f = session.get(User, body.faculty_id)
    if not session.get(Subject, sid) or not f or f.role != "faculty":
        raise HTTPException(404, "Subject or faculty member not found")
    if not session.exec(select(FacultyAssignment).where(FacultyAssignment.faculty_id == f.id, FacultyAssignment.subject_id == sid)).first():
        session.add(FacultyAssignment(faculty_id=f.id, subject_id=sid))
        session.commit()
    return {"ok": True}


@router.delete("/subjects/{sid}/faculty/{fid}")
def unassign_faculty(sid: int, fid: int, _: User = Depends(require("admin")), session: Session = Depends(get_session)):
    a = session.exec(select(FacultyAssignment).where(FacultyAssignment.faculty_id == fid, FacultyAssignment.subject_id == sid)).first()
    if a:
        session.delete(a)
        session.commit()
    return {"ok": True}
