"""Blueprint (learning outcomes, Bloom mix, coverage) and course-pack documents."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..ai.base import AIError
from ..assessment.blueprint import BLOOM, next_code, norm_bloom, propose_outcomes, subject_coverage
from ..db import get_session
from ..deps import require
from ..models import BankItem, Blueprint, CoursePackDoc, LearningOutcome, SyllabusTopic, User
from .schedules import staff_subject

router = APIRouter(prefix="/api", tags=["blueprint"])
Staff = Depends(require("faculty", "admin"))
MAX_DOCS = 20
MAX_DOC_CHARS = 60000


def _out(o: LearningOutcome) -> dict:
    return {"id": o.id, "code": o.code, "text": o.text, "bloom": o.bloom, "topic_id": o.topic_id, "status": o.status}


def _outcome(session: Session, user: User, oid: int) -> LearningOutcome:
    o = session.get(LearningOutcome, oid)
    if not o:
        raise HTTPException(404, "Outcome not found")
    staff_subject(user, o.subject_id, session)
    return o


@router.get("/subjects/{sid}/blueprint")
def get_blueprint(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    outs = session.exec(select(LearningOutcome).where(LearningOutcome.subject_id == sid).order_by(LearningOutcome.id)).all()
    bp = session.get(Blueprint, sid)
    return {"outcomes": [_out(o) for o in outs], "bloom_levels": BLOOM, "bloom_targets": (bp.bloom_targets if bp else {}) or {},
            "min_items_per_outcome": bp.min_items_per_outcome if bp else 3, "coverage": subject_coverage(session, sid)}


class OutcomeIn(BaseModel):
    text: str = Field(min_length=5, max_length=400)
    bloom: str = "apply"
    topic_id: int | None = None
    status: str = Field(default="approved", pattern="^(draft|approved)$")


def _check(session: Session, sid: int, body: OutcomeIn) -> str:
    b = norm_bloom(body.bloom)
    if b not in BLOOM:
        raise HTTPException(422, f"Bloom level must be one of {', '.join(BLOOM)}")
    if body.topic_id is not None:
        t = session.get(SyllabusTopic, body.topic_id)
        if not t or t.subject_id != sid:
            raise HTTPException(422, "Unknown topic")
    return b


@router.post("/subjects/{sid}/outcomes", status_code=201)
def create_outcome(sid: int, body: OutcomeIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    b = _check(session, sid, body)
    codes = [o.code for o in session.exec(select(LearningOutcome).where(LearningOutcome.subject_id == sid)).all()]
    o = LearningOutcome(subject_id=sid, code=next_code(codes), text=body.text.strip(), bloom=b, topic_id=body.topic_id, status=body.status)
    session.add(o)
    session.commit()
    session.refresh(o)
    return _out(o)


@router.put("/outcomes/{oid}")
def update_outcome(oid: int, body: OutcomeIn, user: User = Staff, session: Session = Depends(get_session)):
    o = _outcome(session, user, oid)
    o.bloom, o.text, o.topic_id, o.status = _check(session, o.subject_id, body), body.text.strip(), body.topic_id, body.status
    session.add(o)
    session.commit()
    return _out(o)


@router.delete("/outcomes/{oid}")
def delete_outcome(oid: int, user: User = Staff, session: Session = Depends(get_session)):
    o = _outcome(session, user, oid)
    for i in session.exec(select(BankItem).where(BankItem.outcome_id == oid)).all():
        i.outcome_id = None
        session.add(i)
    session.delete(o)
    session.commit()
    return {"ok": True}


@router.post("/subjects/{sid}/outcomes/propose", status_code=201)
async def propose(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    try:
        made = await propose_outcomes(session, sid)
    except AIError as e:
        raise HTTPException(502, f"Could not draft outcomes right now: {e}")
    return [_out(o) for o in made]


class BlueprintIn(BaseModel):
    bloom_targets: dict[str, float] = {}
    min_items_per_outcome: int = Field(default=3, ge=1, le=50)


@router.put("/subjects/{sid}/blueprint")
def set_blueprint(sid: int, body: BlueprintIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    targets = {}
    for k, v in body.bloom_targets.items():
        nk = norm_bloom(k)
        if nk not in BLOOM or not (0 <= v <= 100):
            raise HTTPException(422, f"Bad Bloom target '{k}': use a level name and 0-100")
        targets[nk] = v
    bp = session.get(Blueprint, sid) or Blueprint(subject_id=sid)
    bp.bloom_targets, bp.min_items_per_outcome = targets, body.min_items_per_outcome
    session.add(bp)
    session.commit()
    return {"ok": True, "coverage": subject_coverage(session, sid)}


class TagIn(BaseModel):
    outcome_id: int | None = None
    bloom: str = ""


@router.put("/bank/{iid}/tag")
def tag_item(iid: int, body: TagIn, user: User = Staff, session: Session = Depends(get_session)):
    i = session.get(BankItem, iid)
    if not i:
        raise HTTPException(404, "Item not found")
    staff_subject(user, i.subject_id, session)
    if body.outcome_id is not None:
        o = session.get(LearningOutcome, body.outcome_id)
        if not o or o.subject_id != i.subject_id:
            raise HTTPException(422, "Unknown outcome")
    b = norm_bloom(body.bloom)
    if b and b not in BLOOM:
        raise HTTPException(422, "Unknown Bloom level")
    i.outcome_id, i.bloom = body.outcome_id, b
    session.add(i)
    session.commit()
    return {"ok": True}


# ---------------- course pack ----------------
class PackIn(BaseModel):
    title: str = Field(min_length=2, max_length=150)
    kind: str = Field(default="other", pattern="^(case|lecture|data|other)$")
    text: str = Field(min_length=20, max_length=MAX_DOC_CHARS)


def _pack_out(d: CoursePackDoc, full: bool = False) -> dict:
    out = {"id": d.id, "title": d.title, "kind": d.kind, "chars": len(d.text), "created_at": d.created_at.isoformat()}
    if full:
        out["text"] = d.text
    return out


@router.get("/subjects/{sid}/pack")
def list_pack(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    return [_pack_out(d) for d in session.exec(select(CoursePackDoc).where(CoursePackDoc.subject_id == sid).order_by(CoursePackDoc.id)).all()]


@router.post("/subjects/{sid}/pack", status_code=201)
def add_pack(sid: int, body: PackIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    if len(session.exec(select(CoursePackDoc).where(CoursePackDoc.subject_id == sid)).all()) >= MAX_DOCS:
        raise HTTPException(409, f"A course pack holds at most {MAX_DOCS} documents")
    d = CoursePackDoc(subject_id=sid, title=body.title.strip(), kind=body.kind, text=body.text.strip(), created_by=user.id)
    session.add(d)
    session.commit()
    session.refresh(d)
    return _pack_out(d)


@router.get("/pack/{did}")
def get_pack_doc(did: int, user: User = Staff, session: Session = Depends(get_session)):
    d = session.get(CoursePackDoc, did)
    if not d:
        raise HTTPException(404, "Document not found")
    staff_subject(user, d.subject_id, session)
    return _pack_out(d, full=True)


@router.delete("/pack/{did}")
def delete_pack_doc(did: int, user: User = Staff, session: Session = Depends(get_session)):
    d = session.get(CoursePackDoc, did)
    if not d:
        raise HTTPException(404, "Document not found")
    staff_subject(user, d.subject_id, session)
    session.delete(d)
    session.commit()
    return {"ok": True}
