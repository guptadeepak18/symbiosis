"""Feedback uptake: after a graded result the student (1) writes what they will change, (2) re-tries a fresh question on their weakest point.
Not part of the mark - it measures whether feedback is acted on, and the improvement is visible to faculty."""
from __future__ import annotations

import logging

from sqlmodel import Session, select

from ..ai.service import ask_json
from ..db import get_engine
from ..models import Assessment, Grade, Question, Subject, UptakeLoop, utcnow
from .grader import effective_score
from .prompts import (UPTAKE_GEN_SYSTEM, UPTAKE_GRADE_SYSTEM, build_uptake_gen_prompt, build_uptake_grade_prompt, new_nonce)
from .schemas import UptakeGen, UptakeGradeOut

log = logging.getLogger("symbiosis.uptake")
NEEDS_WORK_PCT = 75.0
RETRY_MARKS = 5.0


def weakness_notes(g: Grade, q: Question) -> list[str]:
    d = g.detail or {}
    notes = [m for m in (d.get("mistakes") or []) if m and m.lower() != "unanswered"][:3]
    if not notes and q.fmt in ("single_choice", "choice_confidence", "choice_reason"):
        fb = (d.get("option_feedback") or {}).get(d.get("chosen") or "")
        if fb:
            notes = [fb]
    if not notes and d.get("critical_feedback"):
        notes = [d["critical_feedback"][:200]]
    return notes or ["Answer did not meet the question's key points"]


def pick_target(qs: list[Question], grades: dict[int, Grade]) -> tuple[Question, Grade, float] | None:
    best = None
    for q in qs:
        g = grades.get(q.id)
        if not g or not q.marks:
            continue
        pct = 100 * effective_score(g) / q.marks
        if pct < NEEDS_WORK_PCT and (best is None or pct < best[2]):
            best = (q, g, pct)
    return best


async def prepare_uptake(assessment_id: int) -> None:
    """Called when an attempt becomes graded. Creates the loop row; generates the re-try question when there is a weak point."""
    engine = get_engine()
    with Session(engine) as db:
        a = db.get(Assessment, assessment_id)
        if not a or a.status != "graded" or a.mode == "retest" or db.exec(select(UptakeLoop).where(UptakeLoop.assessment_id == assessment_id)).first():
            return
        qs = list(db.exec(select(Question).where(Question.assessment_id == assessment_id).order_by(Question.position)).all())
        grades = {g.question_id: g for g in db.exec(select(Grade).where(Grade.question_id.in_([q.id for q in qs]))).all()}
        tgt = pick_target(qs, grades)
        loop = UptakeLoop(assessment_id=assessment_id, student_id=a.student_id, subject_id=a.subject_id)
        if not tgt:
            loop.status = "not_needed"
            db.add(loop)
            db.commit()
            return
        q, g, pct = tgt
        notes = weakness_notes(g, q)
        loop.target_question_id, loop.topic, loop.original_percent, loop.weakness = q.id, q.topic, round(pct, 1), "; ".join(notes)[:500]
        db.add(loop)
        db.commit()
        subject = db.get(Subject, a.subject_id).name
        orig_prompt, feedback = q.prompt, (g.detail or {}).get("critical_feedback", "")
        loop_id = loop.id
    try:
        gen, _ = await ask_json(task="uptake_gen", system=UPTAKE_GEN_SYSTEM, prompt=build_uptake_gen_prompt(subject=subject, topic=loop.topic, original_prompt=orig_prompt, weakness=notes, feedback=feedback),
                                schema=UptakeGen, purpose="generate", max_tokens=1500, meta={"topic": loop.topic})
        with Session(engine) as db:
            lp = db.get(UptakeLoop, loop_id)
            lp.retry = {"prompt": gen.prompt, "exhibit": gen.exhibit, "marks": RETRY_MARKS, "word_limit": 150}
            lp.retry_secret = {"key_points": gen.key_points[:5], "looks_for": gen.looks_for}
            lp.status = "ready"
            db.add(lp)
            db.commit()
    except Exception as e:  # noqa: BLE001 - job boundary; the student can still write the plan
        log.warning("uptake generation failed for %s: %s", assessment_id, e)
        with Session(engine) as db:
            lp = db.get(UptakeLoop, loop_id)
            lp.status = "failed"
            db.add(lp)
            db.commit()


def score_points(points: list, n_expected: int) -> float:
    """Percent from per-key-point levels; the model never supplies a number."""
    val = {"full": 1.0, "partial": 0.5, "none": 0.0}
    got = [val[p.level] for p in points[:n_expected]]
    got += [0.0] * (n_expected - len(got))
    return round(100 * sum(got) / n_expected, 1) if n_expected else 0.0


async def grade_uptake_retry(loop_id: int) -> None:
    engine = get_engine()
    with Session(engine) as db:
        lp = db.get(UptakeLoop, loop_id)
        if not lp or lp.status != "grading":
            return
        retry, kps, answer = dict(lp.retry), list(lp.retry_secret.get("key_points", [])), lp.retry_answer
    try:
        nonce = new_nonce()
        out, res = await ask_json(task="uptake_grade", system=UPTAKE_GRADE_SYSTEM, prompt=build_uptake_grade_prompt(retry=retry, key_points=kps, answer=answer, nonce=nonce),
                                  schema=UptakeGradeOut, purpose="grade", max_tokens=1500, meta={"answer_text": answer, "n_points": len(kps), "key_points": kps},
                                  validate=lambda o: (_ for _ in ()).throw(ValueError(f"need exactly {len(kps)} points")) if len(o.points) != len(kps) else None)
        pct = score_points(out.points, len(kps))
        with Session(engine) as db:
            lp = db.get(UptakeLoop, loop_id)
            lp.retry_percent = pct
            lp.retry_detail = {**out.model_dump(), "key_points": kps, "looks_for": lp.retry_secret.get("looks_for", ""), "model": res.model}
            lp.status, lp.completed_at = "graded", utcnow()
            db.add(lp)
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("uptake grading failed for loop %s: %s", loop_id, e)
        with Session(engine) as db:
            lp = db.get(UptakeLoop, loop_id)
            lp.status, lp.retry_detail = "plan_saved", {"error": "Grading failed; please submit again."}
            db.add(lp)
            db.commit()


def uptake_view(lp: UptakeLoop | None) -> dict | None:
    if not lp:
        return None
    out = {"status": lp.status, "topic": lp.topic, "weakness": lp.weakness, "original_percent": lp.original_percent, "plan_text": lp.plan_text}
    if lp.status in ("plan_saved", "grading", "graded") and lp.retry:
        out["retry"] = lp.retry
    if lp.status == "graded":
        d = lp.retry_detail or {}
        out.update(retry_answer=lp.retry_answer, retry_percent=lp.retry_percent, improvement=round((lp.retry_percent or 0) - (lp.original_percent or 0), 1),
                   feedback=d.get("critical_feedback", ""), how_to_improve=d.get("how_to_improve", ""), key_points=d.get("key_points", []), points=d.get("points", []))
    if lp.status == "plan_saved" and (lp.retry_detail or {}).get("error"):
        out["error"] = lp.retry_detail["error"]
    return out
