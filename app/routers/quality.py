"""Grader trust: gold set + agreement gate, faculty-override audit, bank item analysis."""
import random

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import Session, select

from ..assessment.gold import clearance, gate_applies, grader_audit, run_gold
from ..assessment.itemstats import analyse_subject
from ..assessment.generator import validate_generation
from ..assessment.schemas import GenAssessment, GenQuestion
from ..assessment.scheduler import spawn
from ..assessment.types import TYPES, get_type
from ..config import get_settings
from ..db import get_session
from ..deps import require
from ..models import Answer, Assessment, GoldItem, GoldRun, Grade, Question, SubjectTypePolicy, User
from .schedules import staff_subject

router = APIRouter(prefix="/api", tags=["quality"])
Staff = Depends(require("faculty", "admin"))


def _gold_out(g: GoldItem) -> dict:
    return {"id": g.id, "type_key": g.type_key, "prompt": g.payload.get("prompt", ""), "marks": g.payload.get("marks"), "answer_text": g.answer_text,
            "faculty_score": g.faculty_score, "created_at": g.created_at.isoformat()}


def _run_out(r: GoldRun | None, detail: bool = False) -> dict | None:
    if not r:
        return None
    out = {"id": r.id, "type_key": r.type_key, "status": r.status, "n": r.n, "qwk": r.qwk, "mae_pct": r.mae_pct, "bias_pct": r.bias_pct, "passed": r.passed, "reason": r.reason,
           "prompt_version": r.prompt_version, "model": r.model, "dual": r.dual, "created_at": r.created_at.isoformat()}
    if detail:
        out["details"] = r.details
    return out


def _gold_type(type_key: str):
    try:
        t = get_type(type_key)
    except KeyError:
        raise HTTPException(400, "Unknown assessment type")
    if not gate_applies(type_key):
        raise HTTPException(400, "Gold sets apply to AI-marked written types (answers marked against a rubric)")
    return t


@router.get("/subjects/{sid}/gold/status")
def gold_status(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    subj = staff_subject(user, sid, session)
    s = get_settings()
    rows = []
    for t in TYPES.values():
        if not t.available or t.key in (subj.disabled_types or []) or not gate_applies(t.key):
            continue
        n = len(session.exec(select(GoldItem).where(GoldItem.subject_id == sid, GoldItem.type_key == t.key)).all())
        c = clearance(session, sid, t.key)
        pol = session.exec(select(SubjectTypePolicy).where(SubjectTypePolicy.subject_id == sid, SubjectTypePolicy.type_key == t.key)).first()
        latest = session.exec(select(GoldRun).where(GoldRun.subject_id == sid, GoldRun.type_key == t.key).order_by(GoldRun.id.desc())).first()
        rows.append({"type_key": t.key, "name": t.name, "gold_items": n, "needed": s.gold_min_items, "cleared": c["cleared"], "reason": c["reason"],
                     "gate_required": bool(pol and pol.gate_required), "run": _run_out(latest)})
    return {"types": rows, "thresholds": {"qwk": s.gold_qwk_min, "mae_pct": s.gold_mae_max_pct, "min_items": s.gold_min_items}}


@router.get("/subjects/{sid}/gold")
def list_gold(sid: int, type_key: str | None = None, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    q = select(GoldItem).where(GoldItem.subject_id == sid)
    if type_key:
        q = q.where(GoldItem.type_key == type_key)
    return [_gold_out(g) for g in session.exec(q.order_by(GoldItem.id.desc())).all()]


class GoldIn(BaseModel):
    type_key: str
    payload: dict
    answer_text: str = Field(min_length=10, max_length=6000)
    faculty_score: float = Field(ge=0)


def _validate_payload(type_key: str, payload: dict) -> GenQuestion:
    atype = get_type(type_key)
    try:
        q = GenQuestion.model_validate(payload)
        validate_generation(atype.fmt, 1)(GenAssessment(title="x", questions=[q]))
    except (ValidationError, ValueError) as e:
        raise HTTPException(422, f"Invalid question: {str(e)[:300]}")
    if not q.rubric:
        raise HTTPException(422, "A gold question needs a rubric")
    return q


@router.post("/subjects/{sid}/gold", status_code=201)
def add_gold(sid: int, body: GoldIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    _gold_type(body.type_key)
    q = _validate_payload(body.type_key, body.payload)
    if body.faculty_score > q.marks:
        raise HTTPException(422, f"Score cannot exceed {q.marks}")
    g = GoldItem(subject_id=sid, type_key=body.type_key, payload=q.model_dump(), answer_text=body.answer_text.strip(), faculty_score=body.faculty_score, created_by=user.id)
    session.add(g)
    session.commit()
    session.refresh(g)
    return _gold_out(g)


@router.delete("/gold/{gid}")
def delete_gold(gid: int, user: User = Staff, session: Session = Depends(get_session)):
    g = session.get(GoldItem, gid)
    if not g:
        raise HTTPException(404, "Gold item not found")
    staff_subject(user, g.subject_id, session)
    session.delete(g)
    session.commit()
    return {"ok": True}


@router.get("/subjects/{sid}/gold/candidates")
def gold_candidates(sid: int, type_key: str, n: int = 5, user: User = Staff, session: Session = Depends(get_session)):
    """Real answers for BLIND marking: no AI score, no student identity is returned."""
    staff_subject(user, sid, session)
    _gold_type(type_key)
    taken = {g.source_question_id for g in session.exec(select(GoldItem).where(GoldItem.subject_id == sid)).all() if g.source_question_id}
    rows = session.exec(select(Question, Answer).join(Answer, Answer.question_id == Question.id).join(Assessment, Question.assessment_id == Assessment.id)
                        .where(Assessment.subject_id == sid, Assessment.type_key == type_key, Assessment.status == "graded")).all()
    pool = [(q, a) for q, a in rows if q.id not in taken and len((a.content.get("text") or "").strip()) >= 40]
    random.shuffle(pool)
    return [{"question_id": q.id, "prompt": q.prompt, "exhibit": q.public.get("exhibit", ""), "marks": q.marks, "answer_key": q.secret.get("answer_key", ""),
             "rubric": q.secret.get("rubric", []), "answer_text": a.content.get("text", "")} for q, a in pool[: max(1, min(n, 10))]]


class FromQuestionIn(BaseModel):
    question_id: int
    faculty_score: float = Field(ge=0)


@router.post("/subjects/{sid}/gold/from-question", status_code=201)
def gold_from_question(sid: int, body: FromQuestionIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    q = session.get(Question, body.question_id)
    a = session.get(Assessment, q.assessment_id) if q else None
    if not q or not a or a.subject_id != sid or a.status != "graded":
        raise HTTPException(404, "Question not found")
    _gold_type(a.type_key)
    if body.faculty_score > q.marks:
        raise HTTPException(422, f"Score cannot exceed {q.marks}")
    if session.exec(select(GoldItem).where(GoldItem.source_question_id == q.id)).first():
        raise HTTPException(409, "Already in the gold set")
    ans = session.exec(select(Answer).where(Answer.question_id == q.id)).first()
    text = ((ans.content if ans else {}).get("text") or "").strip()
    if len(text) < 10:
        raise HTTPException(422, "That answer is too short to use")
    payload = {"prompt": q.prompt, "exhibit": q.public.get("exhibit", ""), "marks": q.marks, "answer_key": q.secret.get("answer_key", ""), "rubric": q.secret.get("rubric", []),
               "word_limit": q.public.get("word_limit"), "topic": q.topic}
    g = GoldItem(subject_id=sid, type_key=a.type_key, payload=payload, answer_text=text, faculty_score=body.faculty_score, source_question_id=q.id, created_by=user.id)
    session.add(g)
    session.commit()
    session.refresh(g)
    return _gold_out(g)


class RunIn(BaseModel):
    type_key: str


@router.post("/subjects/{sid}/gold/run", status_code=202)
async def start_gold_run(sid: int, body: RunIn, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    _gold_type(body.type_key)
    if session.exec(select(GoldRun).where(GoldRun.subject_id == sid, GoldRun.type_key == body.type_key, GoldRun.status == "running")).first():
        raise HTTPException(409, "A validation run is already in progress")
    if not session.exec(select(GoldItem).where(GoldItem.subject_id == sid, GoldItem.type_key == body.type_key)).first():
        raise HTTPException(409, "Add hand-marked answers first")
    r = GoldRun(subject_id=sid, type_key=body.type_key, status="running", started_by=user.id)
    session.add(r)
    session.commit()
    session.refresh(r)
    spawn(run_gold(r.id))
    return {"run_id": r.id}


@router.get("/subjects/{sid}/gold/runs")
def gold_runs(sid: int, type_key: str | None = None, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    q = select(GoldRun).where(GoldRun.subject_id == sid)
    if type_key:
        q = q.where(GoldRun.type_key == type_key)
    return [_run_out(r) for r in session.exec(q.order_by(GoldRun.id.desc()).limit(20)).all()]


@router.get("/gold/runs/{rid}")
def gold_run(rid: int, user: User = Staff, session: Session = Depends(get_session)):
    r = session.get(GoldRun, rid)
    if not r:
        raise HTTPException(404, "Run not found")
    staff_subject(user, r.subject_id, session)
    return _run_out(r, detail=True)


class GateIn(BaseModel):
    required: bool


@router.put("/subjects/{sid}/gate/{type_key}")
def set_gate(sid: int, type_key: str, body: GateIn, user: User = Depends(require("admin")), session: Session = Depends(get_session)):
    """Admin only: require a passing, current gold-set run before this AI-marked type can be used in scheduled (Verified) tests."""
    staff_subject(user, sid, session)
    _gold_type(type_key)
    pol = session.exec(select(SubjectTypePolicy).where(SubjectTypePolicy.subject_id == sid, SubjectTypePolicy.type_key == type_key)).first() or SubjectTypePolicy(subject_id=sid, type_key=type_key)
    pol.gate_required = body.required
    session.add(pol)
    session.commit()
    return {"ok": True, "gate_required": pol.gate_required, "cleared": clearance(session, sid, type_key)["cleared"]}


@router.get("/subjects/{sid}/grader-audit")
def audit(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    staff_subject(user, sid, session)
    return grader_audit(session, sid)


@router.post("/subjects/{sid}/item-analysis")
def item_analysis(sid: int, apply: bool = False, user: User = Staff, session: Session = Depends(get_session)):
    """Statistics for used bank items. With apply=true, flags are saved and clearly bad items are pulled to 'review'."""
    staff_subject(user, sid, session)
    return {"items": analyse_subject(session, sid, apply=apply), "min_attempts": get_settings().item_min_attempts}
