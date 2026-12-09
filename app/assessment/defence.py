"""Answer-then-defend: right after submitting, the student answers short, timed follow-ups aimed at THEIR OWN answers.
A pasted answer the student doesn't understand collapses here; the written-vs-defence gap is reported to faculty."""
from __future__ import annotations

import logging
import random
from datetime import timedelta

from sqlmodel import Session, select

from ..ai.base import AIError
from ..ai.service import ask_json
from ..config import get_settings
from ..db import get_engine
from ..models import Answer, Assessment, DefenceItem, Question, Subject, utcnow
from .grader import LOW_CONFIDENCE, _require_criteria, answer_text_and_facts, finalise_if_ready
from .prompts import DEFENCE_SYSTEM, GRADE_SYSTEM, PROMPT_VERSION, build_defence_grading_prompt, build_defence_prompt, new_nonce
from .schemas import DefenceOut, GradeOut, RubricItem
from .scoring import finalise_grade, normalise_rubric

log = logging.getLogger("symbiosis.defence")

_GENERIC = ("In your own words, explain the main reasoning behind your answer to this question. Then name one assumption you made "
            "and say what would change in your answer if that assumption were wrong.")


def defence_marks(settings: dict) -> tuple[int, float]:
    k = int(settings.get("defence_items", 0) or 0)
    w = float(settings.get("defence_weight_pct", 0) or 0)
    total = float(settings.get("total_marks") or 0)
    return k, round(total * w / 100 / k, 2) if k and w and total else 0.0


async def prepare_defence(assessment_id: int) -> None:
    engine = get_engine()
    try:
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            k, marks_each = defence_marks(a.settings or {})
            qs = list(db.exec(select(Question).where(Question.assessment_id == assessment_id).order_by(Question.position)).all())
            answers = {x.question_id: x.content for x in db.exec(select(Answer).where(Answer.question_id.in_([q.id for q in qs]))).all()}
            subj = db.get(Subject, a.subject_id)
            cands = []
            for q in qs:
                text, _facts, empty = answer_text_and_facts(q, answers.get(q.id, {}))
                if not empty:
                    cands.append((q, text))
            random.shuffle(cands)
            cands.sort(key=lambda c: -c[0].marks)
            picked = cands[:k]
            if not picked or marks_each <= 0:
                a.defence_required = False
                a.status = "grading" if a.status == "defence_prep" else a.status
                db.add(a)
                db.commit()
                done = True
            else:
                done = False
                payload = [{"q": q.position, "prompt": q.prompt, "exhibit": q.public.get("exhibit", ""), "key": q.secret.get("answer_key", "") or str(q.secret.get("correct_option", "")),
                            "answer": text} for q, text in picked]
                subject_name, seconds = subj.name, int((a.settings or {}).get("defence_seconds", 90))
        if done:
            await finalise_if_ready(assessment_id)
            return
        by_pos: dict[int, object] = {}
        try:
            out, _ = await ask_json(task="defence", system=DEFENCE_SYSTEM, prompt=build_defence_prompt(subject=subject_name, items=payload, marks_each=marks_each),
                                    schema=DefenceOut, purpose="generate", max_tokens=4000,
                                    meta={"positions": [p["q"] for p in payload], "marks": marks_each},
                                    validate=lambda d: (_ for _ in ()).throw(ValueError("no items")) if not d.items else None)
            by_pos = {x.q: x for x in out.items if x.prompt.strip()}
        except (AIError, ValueError) as e:
            log.warning("defence generation fell back to generic probes: %s", e)
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            pos = 0
            for q, _text in picked:
                pos += 1
                d = by_pos.get(q.position)
                prompt = d.prompt.strip() if d else _GENERIC
                looks = d.looks_for if d else (q.secret.get("answer_key") or "")
                rubric = [r.model_dump() for r in normalise_rubric(d.rubric if d else [], marks_each)]
                db.add(DefenceItem(assessment_id=a.id, question_id=q.id, position=pos, prompt=prompt, marks=marks_each, seconds=seconds,
                                   secret={"looks_for": looks, "rubric": rubric}))
            a.status = "defence"
            a.defence_expires_at = utcnow() + timedelta(minutes=get_settings().defence_expiry_minutes)
            db.add(a)
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("defence preparation failed for %s", assessment_id)
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            if a:  # never strand the student: skip the defence and grade the written work
                a.defence_required = False
                if a.status == "defence_prep":
                    a.status = "grading"
                a.settings = {**(a.settings or {}), "defence_error": str(e)[:200]}
                db.add(a)
                db.commit()
        await finalise_if_ready(assessment_id)


def current_item(db: Session, assessment_id: int) -> DefenceItem | None:
    return db.exec(select(DefenceItem).where(DefenceItem.assessment_id == assessment_id, DefenceItem.status == "pending").order_by(DefenceItem.position)).first()


def item_deadline(item: DefenceItem):
    return item.presented_at + timedelta(seconds=item.seconds) if item.presented_at else None


async def grade_defence_item(item_id: int) -> None:
    engine = get_engine()
    aid = 0
    try:
        with Session(engine) as db:
            it = db.get(DefenceItem, item_id)
            aid = it.assessment_id
            q = db.get(Question, it.question_id)
            written = db.exec(select(Answer).where(Answer.question_id == q.id)).first()
            original, _f, _e = answer_text_and_facts(q, written.content if written else {})
            item = {"prompt": it.prompt, "marks": it.marks, "looks_for": it.secret.get("looks_for", ""), "rubric": it.secret["rubric"]}
            answer = it.answer
            qprompt = q.prompt
        if not answer.strip():
            with Session(engine) as db:
                it = db.get(DefenceItem, item_id)
                it.score, it.graded, it.confidence = 0.0, True, 1.0
                it.detail = {"note": "No answer within the time limit." if it.status == "timeout" else "No answer.", "criteria": [],
                             "critical_feedback": "No follow-up answer was given, so this part earned no marks.", "mistakes": ["Unanswered"], "strengths": [], "how_to_improve": ""}
                db.add(it)
                db.commit()
        else:
            prompt = build_defence_grading_prompt(item=item, original_question=qprompt, original_answer=original, answer=answer[: get_settings().max_answer_chars], nonce=new_nonce())
            out, res = await ask_json(task="grade", system=GRADE_SYSTEM, prompt=prompt, schema=GradeOut, purpose="grade", max_tokens=3000,
                                      meta={"criteria": item["rubric"], "answer_text": answer, "marks": it.marks}, validate=_require_criteria)
            score, criteria = finalise_grade(out, item["rubric"], item["marks"])
            with Session(engine) as db:
                it = db.get(DefenceItem, item_id)
                it.score, it.graded, it.confidence = score, True, min(max(out.confidence, 0), 1)
                it.detail = {**out.model_dump(), "criteria": [c.model_dump() for c in criteria], "model": res.model}
                db.add(it)
                db.commit()
        await finalise_if_ready(aid)
    except Exception as e:  # noqa: BLE001
        log.exception("defence grading failed for item %s", item_id)
        with Session(engine) as db:
            it = db.get(DefenceItem, item_id)
            if it:  # keep the attempt moving; faculty can re-grade
                it.score, it.graded, it.confidence = 0.0, True, 0.0
                it.detail = {"note": f"Automatic grading failed: {e}"[:300], "criteria": [], "critical_feedback": "This follow-up could not be graded automatically; faculty will review it.", "mistakes": [], "strengths": []}
                db.add(it)
                db.commit()
        if aid:
            await finalise_if_ready(aid)


def resolve_timeouts() -> list[int]:
    """Mark overdue follow-ups as timed out. Returns ids of items that now need (zero-)grading."""
    now, grace = utcnow(), get_settings().defence_grace_seconds
    to_grade: list[int] = []
    with Session(get_engine()) as db:
        for it in db.exec(select(DefenceItem).where(DefenceItem.status == "pending")).all():
            a = db.get(Assessment, it.assessment_id)
            late = (it.presented_at and now > it.presented_at + timedelta(seconds=it.seconds + grace)) or (a.defence_expires_at and now > a.defence_expires_at)
            if late:
                it.status, it.answered_at = "timeout", now
                db.add(it)
                to_grade.append(it.id)
        db.commit()
        for aid in {db.get(DefenceItem, i).assessment_id for i in to_grade}:
            a = db.get(Assessment, aid)
            if a.status == "defence" and current_item(db, aid) is None:
                a.status = "grading"
                db.add(a)
        db.commit()
    return to_grade
