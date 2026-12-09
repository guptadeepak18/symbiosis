"""Builds the questions for one student's attempt: approved question-bank items and/or fresh AI questions (per faculty's ratio),
with unique numbers for templated numerical items, blind verification of AI questions, and marks scaled to the test's total."""
from __future__ import annotations

import logging
import math
import random

from sqlmodel import Session, select

from ..ai.base import AIError
from ..config import get_settings
from ..db import get_engine
from ..models import Assessment, BankItem, Question, Subject, SubjectTypePolicy, SyllabusTopic, User
from .blueprint import outcomes_for_generation, pack_for_generation
from .generator import generate_questions, question_row
from .safe_eval import instantiate
from .schemas import GenQuestion
from .types import get_type
from .verify import verify_questions

log = logging.getLogger("symbiosis.compose")


def effective_bank_pct(session: Session, subject_id: int, type_key: str) -> int:
    pol = session.exec(select(SubjectTypePolicy).where(SubjectTypePolicy.subject_id == subject_id, SubjectTypePolicy.type_key == type_key)).first()
    if not pol:
        return 0
    return max(0, min(100, pol.admin_bank_pct if pol.admin_bank_pct is not None else pol.faculty_bank_pct))


def pick_bank_items(session: Session, *, subject_id: int, type_key: str, difficulty: str, topic_titles: list[str], student_id: int, n: int) -> list[BankItem]:
    if n <= 0:
        return []
    seen = {q.bank_item_id for q in session.exec(
        select(Question).join(Assessment, Question.assessment_id == Assessment.id).where(Assessment.student_id == student_id, Question.bank_item_id.is_not(None))
    ).all()}
    items = [i for i in session.exec(select(BankItem).where(BankItem.subject_id == subject_id, BankItem.type_key == type_key, BankItem.status == "approved")).all()
             if i.id not in seen]
    random.shuffle(items)
    items.sort(key=lambda i: (0 if i.difficulty == difficulty else 1, 0 if (not topic_titles or i.topic in topic_titles) else 1, i.times_used))
    return items[:n]


async def verified_ai_questions(*, n: int, verify: bool, gen_kwargs: dict, seed_prefix: str, subject_name: str, topic_titles: list[str]) -> tuple[list[tuple[GenQuestion, dict]], dict]:
    """Generate n AI questions (instantiated), verify them blind, replace failures once. Returns [(concrete question, verification)]."""
    atype = gen_kwargs["atype"]
    summary = {"generated": 0, "failed_first_pass": 0, "replaced": 0, "unverified": 0, "dropped": 0}
    pool = await generate_questions(count=n, **gen_kwargs)
    concrete = [instantiate(q, f"{seed_prefix}:{i}") for i, q in enumerate(pool)]
    summary["generated"] = len(concrete)
    if not verify:
        return [(q, {"ok": None, "skipped": True, "issues": [], "method": "not run"}) for q in concrete], summary
    results = await verify_questions(qs=concrete, fmt=atype.fmt, subject_name=subject_name, topic_titles=topic_titles)
    keep = [(q, r) for q, r in zip(concrete, results) if r["ok"] is not False]
    bad = [(q, r) for q, r in zip(concrete, results) if r["ok"] is False]
    summary["failed_first_pass"] = len(bad)
    if bad:
        try:
            extra = await generate_questions(count=len(bad), **{**gen_kwargs, "note": "Previous attempts at some questions were rejected for quality; write especially clear, unambiguous, self-contained ones."})
            conc2 = [instantiate(q, f"{seed_prefix}:r{i}") for i, q in enumerate(extra)]
            res2 = await verify_questions(qs=conc2, fmt=atype.fmt, subject_name=subject_name, topic_titles=topic_titles)
            ok2 = [(q, r) for q, r in zip(conc2, res2) if r["ok"] is not False]
            keep += ok2
            summary["replaced"] = len(ok2)
        except AIError as e:
            log.warning("replacement generation failed: %s", e)
    need = max(1, math.ceil(0.6 * n))
    readd = bad[: max(0, need - len(keep))]  # not enough good questions: keep the least-bad ones, flagged as failed verification
    keep += readd
    summary["kept_flagged"] = len(readd)
    summary["dropped"] = len(bad) - len(readd)
    summary["unverified"] = sum(1 for _, r in keep if r["ok"] is None)
    return keep[:n], summary


def scale_marks(qs: list[GenQuestion], target: float) -> None:
    total = sum(q.marks for q in qs)
    if total <= 0:
        return
    f, running = target / total, 0.0
    for i, q in enumerate(qs):
        q.marks = round(q.marks * f, 2) if i < len(qs) - 1 else round(target - running, 2)
        running += q.marks


async def compose_assessment(assessment_id: int) -> None:
    """Background job: fills an Assessment with questions (bank + AI), then marks it ready."""
    engine = get_engine()
    s = get_settings()
    try:
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            subj = db.get(Subject, a.subject_id)
            student = db.get(User, a.student_id)
            atype = get_type(a.type_key)
            topics = []
            all_topics = list(db.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == subj.id).order_by(SyllabusTopic.unit_no)).all())
            topics = [t for t in all_topics if t.id in a.topic_ids] if a.topic_ids else all_topics
            topic_dicts = [{"unit_no": t.unit_no, "title": t.title, "content": t.content or t.outcomes} for t in topics]
            titles = [t["title"] for t in topic_dicts] if a.topic_ids else []
            recent = [q.prompt for q in db.exec(
                select(Question).join(Assessment, Question.assessment_id == Assessment.id)
                .where(Assessment.student_id == a.student_id, Assessment.subject_id == subj.id).order_by(Question.id.desc()).limit(15)).all()]
            n, mode, st = a.num_questions, a.mode, dict(a.settings or {})
            pct = effective_bank_pct(db, subj.id, atype.key)
            bank = pick_bank_items(db, subject_id=subj.id, type_key=atype.key, difficulty=a.difficulty, topic_titles=titles, student_id=a.student_id,
                                   n=round(n * pct / 100))
            bank_payloads = [(b.id, GenQuestion.model_validate(b.payload), b.verification) for b in bank]
            gen_kwargs = dict(atype=atype, subject_name=subj.name, syllabus_text=subj.syllabus_text, faculty_guidance=subj.faculty_guidance,
                              programme=student.programme or "", year=student.year, topics=topic_dicts, difficulty=a.difficulty, recent_prompts=recent,
                              outcomes=outcomes_for_generation(db, subj.id) or None, pack=pack_for_generation(db, subj.id, [t["title"] for t in topic_dicts]) or None)
            if mode == "retest" and len(topic_dicts) > 1:
                gen_kwargs["note"] = ("This is a spaced re-test. Spread the questions across ALL listed topics (at least one per topic where the count allows), "
                                      "and make them fresh scenarios, not textbook examples.")
            subject_name, topic_titles_all = subj.name, [t["title"] for t in topic_dicts]
        n_ai = n - len(bank_payloads)
        ai_items, vsum = ([], {})
        if n_ai > 0:
            ai_items, vsum = await verified_ai_questions(n=n_ai, verify=(mode in ("verified", "retest") or s.verify_practice), gen_kwargs=gen_kwargs,
                                                        seed_prefix=f"{assessment_id}", subject_name=subject_name, topic_titles=topic_titles_all)
        items: list[tuple[GenQuestion, str, int | None, dict]] = []
        for bid, payload, ver in bank_payloads:
            items.append((instantiate(payload, f"{assessment_id}:bank{bid}"), "bank", bid, ver or {}))
        for q, r in ai_items:
            items.append((q, "ai", None, r))
        random.shuffle(items)
        if not items:
            raise AIError("No questions could be produced")
        if st.get("total_marks"):
            scale_marks([i[0] for i in items], round(st["total_marks"] * (1 - st.get("defence_weight_pct", 0) / 100), 2))
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            for pos, (q, src, bid, ver) in enumerate(items, 1):
                db.add(question_row(a.id, pos, atype.fmt, q, source=src, bank_item_id=bid, verification=ver))
                if bid:
                    bi = db.get(BankItem, bid)
                    bi.times_used += 1
                    db.add(bi)
            a.composition = {"requested_bank_pct": pct, "bank_questions": len(bank_payloads), "ai_questions": len(ai_items),
                             "bank_shortfall": max(0, round(n * pct / 100) - len(bank_payloads)), "verification": vsum}
            a.title = a.title or f"{atype.name}: {subject_name}"
            a.instructions = a.instructions or ""
            a.status, a.error = "ready", ""
            db.add(a)
            db.commit()
    except Exception as e:  # noqa: BLE001 - job boundary
        log.exception("composition failed for assessment %s", assessment_id)
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            if a:
                a.status = "failed"
                a.error = (str(e) if isinstance(e, AIError) else f"Could not prepare the assessment: {e}")[:500]
                db.add(a)
                db.commit()
