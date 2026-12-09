from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import Session, select

from ..assessment.bank import run_bank_job
from ..assessment.compose import effective_bank_pct
from ..assessment.generator import validate_generation
from ..assessment.safe_eval import validate_template, is_template
from ..assessment.schemas import GenAssessment, GenQuestion
from ..assessment.types import TYPES, get_type
from ..db import get_session
from ..deps import require
from ..models import BankItem, BankJob, Subject, SubjectTypePolicy, User
from .assessments import spawn
from .schedules import staff_subject

router = APIRouter(prefix="/api", tags=["bank"])
Staff = Depends(require("faculty", "admin"))


def item_out(i: BankItem) -> dict:
    return {"id": i.id, "subject_id": i.subject_id, "type_key": i.type_key, "type_name": TYPES[i.type_key].name if i.type_key in TYPES else i.type_key,
            "difficulty": i.difficulty, "topic": i.topic, "status": i.status, "source": i.source, "payload": i.payload, "verification": i.verification,
            "outcome_id": i.outcome_id, "bloom": i.bloom, "flags": i.flags or [], "times_used": i.times_used, "avg_percent": round(100 * i.score_sum / i.times_used, 1) if i.times_used else None, "reports": i.reports}


def _check_payload(type_key: str, payload: dict) -> GenQuestion:
    atype = get_type(type_key)
    try:
        q = GenQuestion.model_validate(payload)
        validate_generation(atype.fmt, 1)(GenAssessment(title="x", questions=[q]))
        if is_template(q):
            validate_template(q)
    except (ValidationError, ValueError) as e:
        raise HTTPException(422, f"Invalid question: {str(e)[:400]}")
    return q


class GenIn(BaseModel):
    subject_id: int
    type_key: str
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")
    count: int = Field(default=5, ge=1, le=10)
    topic_ids: list[int] = []
    outcome_id: int | None = None


@router.post("/bank/generate", status_code=202)
async def generate(body: GenIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, body.subject_id, session)
    try:
        get_type(body.type_key)
    except KeyError:
        raise HTTPException(400, "Unknown or unavailable assessment type")
    job = BankJob(subject_id=body.subject_id, type_key=body.type_key, requested=body.count, created_by=user.id)
    session.add(job)
    session.commit()
    session.refresh(job)
    spawn(run_bank_job(job.id, body.difficulty, body.topic_ids, body.outcome_id))
    return {"job_id": job.id}


@router.get("/bank/jobs")
def jobs(subject_id: int, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, subject_id, session)
    return [{"id": j.id, "type_key": j.type_key, "requested": j.requested, "created": j.created, "status": j.status, "message": j.message}
            for j in session.exec(select(BankJob).where(BankJob.subject_id == subject_id).order_by(BankJob.id.desc()).limit(8)).all()]


@router.get("/bank")
def list_items(subject_id: int, type_key: str | None = None, status: str | None = None, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, subject_id, session)
    q = select(BankItem).where(BankItem.subject_id == subject_id).order_by(BankItem.id.desc())
    if type_key:
        q = q.where(BankItem.type_key == type_key)
    if status:
        q = q.where(BankItem.status == status)
    return [item_out(i) for i in session.exec(q).all()]


class ItemIn(BaseModel):
    subject_id: int | None = None
    type_key: str | None = None
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")
    payload: dict


@router.post("/bank", status_code=201)
def create_item(body: ItemIn, user: User = Staff, session: Session = Depends(get_session)):
    if not body.subject_id or not body.type_key:
        raise HTTPException(400, "subject_id and type_key required")
    staff_subject(user, body.subject_id, session)
    q = _check_payload(body.type_key, body.payload)
    i = BankItem(subject_id=body.subject_id, type_key=body.type_key, difficulty=body.difficulty, topic=q.topic, source="manual", payload=q.model_dump(), created_by=user.id)
    session.add(i)
    session.commit()
    session.refresh(i)
    return item_out(i)


def _item(iid: int, user: User, session: Session) -> BankItem:
    i = session.get(BankItem, iid)
    if not i:
        raise HTTPException(404, "Item not found")
    staff_subject(user, i.subject_id, session)
    return i


@router.put("/bank/{iid}")
def edit_item(iid: int, body: ItemIn, user: User = Staff, session: Session = Depends(get_session)):
    i = _item(iid, user, session)
    q = _check_payload(i.type_key, body.payload)
    i.payload, i.difficulty, i.topic = q.model_dump(), body.difficulty, q.topic
    i.status = "draft"  # edited items must be re-approved
    session.add(i)
    session.commit()
    return item_out(i)


@router.post("/bank/{iid}/approve")
def approve(iid: int, user: User = Staff, session: Session = Depends(get_session)):
    i = _item(iid, user, session)
    i.status, i.approved_by = "approved", user.id
    session.add(i)
    session.commit()
    return item_out(i)


@router.post("/bank/{iid}/retire")
def retire(iid: int, user: User = Staff, session: Session = Depends(get_session)):
    i = _item(iid, user, session)
    i.status = "retired"
    session.add(i)
    session.commit()
    return item_out(i)


@router.delete("/bank/{iid}")
def delete_item(iid: int, user: User = Staff, session: Session = Depends(get_session)):
    i = _item(iid, user, session)
    if i.times_used:
        raise HTTPException(409, "This item has been used in tests; retire it instead")
    session.delete(i)
    session.commit()
    return {"ok": True}


# ---------------- bank / AI mix policy per subject x type ----------------
@router.get("/subjects/{sid}/policies")
def policies(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    subj = staff_subject(user, sid, session)
    out = []
    for t in TYPES.values():
        if not t.available or t.key in (subj.disabled_types or []):
            continue
        pol = session.exec(select(SubjectTypePolicy).where(SubjectTypePolicy.subject_id == sid, SubjectTypePolicy.type_key == t.key)).first()
        approved = len(session.exec(select(BankItem).where(BankItem.subject_id == sid, BankItem.type_key == t.key, BankItem.status == "approved")).all())
        out.append({"type_key": t.key, "name": t.name, "category": t.category, "faculty_bank_pct": pol.faculty_bank_pct if pol else 0,
                    "admin_bank_pct": pol.admin_bank_pct if pol else None, "effective_pct": effective_bank_pct(session, sid, t.key), "approved_items": approved,
                    "gate_required": bool(pol and pol.gate_required)})
    return out


class PolicyIn(BaseModel):
    bank_pct: int | None = Field(default=None, ge=0, le=100)
    admin_bank_pct: int | None = Field(default=None, ge=0, le=100)
    clear_admin: bool = False


@router.put("/subjects/{sid}/policies/{type_key}")
def set_policy(sid: int, type_key: str, body: PolicyIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    if type_key not in TYPES:
        raise HTTPException(404, "Unknown type")
    if (body.admin_bank_pct is not None or body.clear_admin) and user.role != "admin":
        raise HTTPException(403, "Only an admin can override the question-bank ratio")
    pol = session.exec(select(SubjectTypePolicy).where(SubjectTypePolicy.subject_id == sid, SubjectTypePolicy.type_key == type_key)).first() \
        or SubjectTypePolicy(subject_id=sid, type_key=type_key)
    if body.bank_pct is not None:
        pol.faculty_bank_pct = body.bank_pct
    if body.clear_admin:
        pol.admin_bank_pct = None
    elif body.admin_bank_pct is not None:
        pol.admin_bank_pct = body.admin_bank_pct
    session.add(pol)
    session.commit()
    return {"ok": True, "effective_pct": effective_bank_pct(session, sid, type_key)}
