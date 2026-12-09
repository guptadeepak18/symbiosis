from __future__ import annotations

import asyncio
import logging
from collections import defaultdict

from sqlmodel import Session, select

from ..ai.base import AIError
from ..ai.service import ask_json
from ..config import get_settings
from ..db import get_engine
from ..models import Answer, Assessment, BankItem, DefenceItem, Grade, Question, Subject
from .prompts import (ADJUDICATE_SYSTEM, GRADE_SECOND_MARKER, GRADE_SYSTEM, PROMPT_VERSION, SUMMARY_SYSTEM, build_adjudication_prompt,
                      build_grading_prompt, build_summary_prompt, new_nonce)
from .schemas import GradeOut, SummaryOut
from .scoring import band, calibrated_fraction, calibration_profile, finalise_grade, kendall_tau, numeric_match, word_count
from .types import CHOICE_CONFIDENCE, CHOICE_REASON, NUMERIC, RANKING, SINGLE_CHOICE, get_type

log = logging.getLogger("symbiosis.grader")
LOW_CONFIDENCE = 0.6
_LOCKS: dict[int, asyncio.Lock] = {}


def answer_text_and_facts(q: Question, content: dict) -> tuple[str, list[str], bool]:
    """Render the student's answer as text for the grader + system-computed facts. Returns (text, facts, is_empty)."""
    sec, pub = q.secret, q.public
    facts: list[str] = []
    fmt = q.fmt
    if fmt == CHOICE_REASON:
        choice, reason = (content.get("choice") or "").strip(), (content.get("reason") or "").strip()
        if not choice and not reason:
            return "", facts, True
        facts.append(f"Student chose option {choice or '(none)'}; the correct option is {sec.get('correct_option')} "
                     f"({'CORRECT' if choice == sec.get('correct_option') else 'WRONG'}).")
        fb = (sec.get("option_feedback") or {}).get(choice)
        if fb:
            facts.append(f"The misconception behind the chosen option: {fb}")
        return f"Chosen option: {choice}\nReasoning: {reason}", facts, False
    if fmt == NUMERIC:
        val, work = str(content.get("value") or "").strip(), (content.get("working") or "").strip()
        if not val and not work:
            return "", facts, True
        m = numeric_match(val, sec.get("correct_value"), sec.get("tolerance_pct", 1.0))
        facts.append(f"Student's final value '{val}' {'MATCHES' if m else 'DOES NOT MATCH'} the key value "
                     f"{sec.get('correct_value')} {pub.get('unit', '')} (tolerance {sec.get('tolerance_pct', 1)}%).")
        return f"Final value: {val}\nWorking:\n{work}", facts, False
    if fmt == RANKING:
        order, just = content.get("order") or [], (content.get("justification") or "").strip()
        if not order and not just:
            return "", facts, True
        names = {i["id"]: i["text"] for i in pub.get("items", [])}
        tau = kendall_tau(order, sec.get("correct_order", []))
        facts.append(f"Agreement of student's ranking with expert ranking (Kendall tau, -1..1): {tau}.")
        ranked = "\n".join(f"{n}. {names.get(i, i)}" for n, i in enumerate(order, 1))
        return f"Student's ranking (most important first):\n{ranked}\nJustification:\n{just}", facts, False
    text = (content.get("text") or "").strip()
    lim = pub.get("word_limit")
    if text and lim:
        wc = word_count(text)
        facts.append(f"Word count: {wc} (limit {lim})" + (" - EXCEEDS LIMIT" if wc > lim * 1.1 else ""))
    return text, facts, not text


def grade_auto(q: Question, content: dict) -> tuple[float, dict]:
    sec = q.secret
    choice = (content.get("choice") or "").strip()
    correct = choice == sec.get("correct_option")
    detail = {"correct": correct, "chosen": choice, "correct_option": sec.get("correct_option"),
              "explanation": sec.get("explanation", ""), "option_feedback": sec.get("option_feedback", {})}
    if not choice:
        detail["note"] = "Unanswered"
        return 0.0, detail
    if q.fmt == CHOICE_CONFIDENCE:
        conf = content.get("confidence")
        detail["confidence"] = conf
        return round(q.marks * calibrated_fraction(correct, conf), 2), detail
    return (q.marks if correct else 0.0), detail


def _require_criteria(g: GradeOut) -> None:
    if not g.criteria:
        raise ValueError("criteria must not be empty")


async def _mark(q: Question, prompt: str, system: str, purpose: str, text: str, task: str = "grade"):
    out, res = await ask_json(task=task, system=system, prompt=prompt, schema=GradeOut, purpose=purpose, max_tokens=4000,
                              meta={"criteria": q.secret["rubric"], "answer_text": text, "marks": q.marks}, validate=_require_criteria)
    score, criteria = finalise_grade(out, q.secret["rubric"], q.marks)
    return out, score, criteria, res


def _no_answer_grade(q: Question) -> Grade:
    return Grade(question_id=q.id, score=0, max_score=q.marks, auto=True, confidence=1.0, provider="system", prompt_version=PROMPT_VERSION,
                 detail={"note": "No answer provided.", "criteria": [], "critical_feedback": "No answer was submitted for this question.",
                         "strengths": [], "mistakes": ["Unanswered"], "how_to_improve": "Attempt every question; partial reasoning earns partial marks."})


async def _grade_ai(q: Question, content: dict, guidance: str, dual: bool, anchors: list[dict] | None = None) -> Grade:
    text, facts, empty = answer_text_and_facts(q, content)
    if empty:
        return _no_answer_grade(q)
    secret = q.secret
    qd = {"prompt": q.prompt, "marks": q.marks, "fmt": q.fmt, "exhibit": q.public.get("exhibit", ""), "options": q.public.get("options", []),
          "answer_key": secret.get("answer_key", ""), "rubric": secret["rubric"]}
    prompt = build_grading_prompt(question=qd, answer_text=text[: get_settings().max_answer_chars], facts=facts, nonce=new_nonce(), grading_guidance=guidance, anchors=anchors)
    if not dual:
        out, score, criteria, res = await _mark(q, prompt, GRADE_SYSTEM, "grade", text)
        conf = min(max(out.confidence, 0.0), 1.0)
        detail = {**out.model_dump(), "criteria": [c.model_dump() for c in criteria], "facts": facts}
        return Grade(question_id=q.id, score=score, max_score=q.marks, detail=detail, confidence=conf, flagged=conf < LOW_CONFIDENCE,
                     provider=res.provider, model=res.model, prompt_version=PROMPT_VERSION, raw_response=res.text[:20000])
    # --- two independent markers; adjudicate on material disagreement ---
    prompt_b = build_grading_prompt(question=qd, answer_text=text[: get_settings().max_answer_chars], facts=facts, nonce=new_nonce(), grading_guidance=guidance, anchors=anchors)
    (oa, sa, ca, ra), (ob, sb, cb, rb) = await asyncio.gather(_mark(q, prompt, GRADE_SYSTEM, "grade", text),
                                                               _mark(q, prompt_b, GRADE_SYSTEM + GRADE_SECOND_MARKER, "grade", text))
    tol = get_settings().dual_grading_tolerance
    dual_info = {"marker_a": sa, "marker_b": sb, "adjudicated": False}
    base = {"facts": facts}
    if q.marks and abs(sa - sb) / q.marks <= tol:
        crits = [c.model_copy(update={"score": round((x.score + y.score) / 2, 2)}) for x, y in zip(ca, cb) for c in [x]]
        score = round(min(sum(c.score for c in crits), q.marks), 2)
        conf = min(oa.confidence, ob.confidence)
        detail = {**oa.model_dump(), **base, "criteria": [c.model_dump() for c in crits], "dual": dual_info}
        return Grade(question_id=q.id, score=score, max_score=q.marks, detail=detail, confidence=min(max(conf, 0.0), 1.0), flagged=conf < LOW_CONFIDENCE,
                     provider=ra.provider, model=ra.model, prompt_version=PROMPT_VERSION, raw_response=(ra.text + "\n---\n" + rb.text)[:20000])
    brief = lambda o, s, c: {"score": s, "criteria": [x.model_dump() for x in c], "critical_feedback": o.critical_feedback}  # noqa: E731
    adj_prompt = build_adjudication_prompt(base_prompt=prompt, a=brief(oa, sa, ca), b=brief(ob, sb, cb))
    try:
        oc, sc, cc, rc = await _mark(q, adj_prompt, ADJUDICATE_SYSTEM, "adjudicate", text, task="adjudicate")
    except AIError as e:  # adjudicator unavailable: fall back to the mean, but send it to faculty
        log.warning("adjudication failed: %s", e)
        score = round((sa + sb) / 2, 2)
        detail = {**oa.model_dump(), **base, "criteria": [c.model_dump() for c in ca], "dual": {**dual_info, "adjudication_failed": str(e)[:200]}}
        return Grade(question_id=q.id, score=score, max_score=q.marks, detail=detail, confidence=0.3, flagged=True, provider=ra.provider, model=ra.model,
                     prompt_version=PROMPT_VERSION, raw_response=ra.text[:20000])
    conf = min(max(oc.confidence, 0.0), 1.0)
    dual_info.update(adjudicated=True, adjudicator_model=rc.model, note=oc.adjudication_note)
    detail = {**oc.model_dump(), **base, "criteria": [c.model_dump() for c in cc], "dual": dual_info}
    return Grade(question_id=q.id, score=sc, max_score=q.marks, detail=detail, confidence=conf, flagged=conf < LOW_CONFIDENCE, provider=rc.provider,
                 model=rc.model, prompt_version=PROMPT_VERSION, raw_response=rc.text[:20000])


def effective_score(g: Grade) -> float:
    return g.override_score if g.override_score is not None else g.score


async def grade_assessment(assessment_id: int, force: bool = False) -> None:
    """Background job: grades the written answers (those without a grade yet, or all when force)."""
    engine = get_engine()
    s = get_settings()
    sem = asyncio.Semaphore(s.grading_concurrency)
    try:
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            if a.status == "submitted":
                a.status, a.error = "grading", ""
                db.add(a)
                db.commit()
            atype = get_type(a.type_key)
            dual = s.enable_dual_grading and a.mode == "verified"
            from .gold import load_anchors
            anchors = load_anchors(db, a.subject_id, a.type_key)
            questions = list(db.exec(select(Question).where(Question.assessment_id == assessment_id).order_by(Question.position)).all())
            answers = {x.question_id: x.content for x in db.exec(select(Answer).where(Answer.question_id.in_([q.id for q in questions]))).all()}
            existing = {g.question_id for g in db.exec(select(Grade).where(Grade.question_id.in_([q.id for q in questions]))).all()}
            if force:
                for g in db.exec(select(Grade).where(Grade.question_id.in_([q.id for q in questions]))).all():
                    db.delete(g)
                existing = set()
                db.commit()
        todo = [q for q in questions if q.id not in existing]
        new_grades: list[Grade] = []
        errors: list[str] = []

        async def run(q: Question):
            content = answers.get(q.id, {})
            try:
                if q.fmt in (SINGLE_CHOICE, CHOICE_CONFIDENCE):
                    score, detail = grade_auto(q, content)
                    new_grades.append(Grade(question_id=q.id, score=score, max_score=q.marks, detail=detail, auto=True, provider="system", prompt_version=PROMPT_VERSION))
                else:
                    async with sem:
                        new_grades.append(await _grade_ai(q, content, atype.grading_guidance, dual, anchors))
            except Exception as e:  # noqa: BLE001
                log.exception("grading q%s failed", q.id)
                errors.append(f"Q{q.position}: {e}")

        await asyncio.gather(*(run(q) for q in todo))
        with Session(engine) as db:
            for g in new_grades:
                db.add(g)
            db.commit()
            a = db.get(Assessment, assessment_id)
            if errors:
                msg = "; ".join(errors)[:500]
                if a.status in ("grading", "submitted"):
                    a.status, a.error = "grading_failed", msg
                else:  # still in the defence phase: remember it so finalisation can report it
                    a.settings = {**(a.settings or {}), "grading_error": msg}
                db.add(a)
                db.commit()
                return
            if (a.settings or {}).get("grading_error"):
                a.settings = {k: v for k, v in a.settings.items() if k != "grading_error"}
                db.add(a)
                db.commit()
        await finalise_if_ready(assessment_id)
    except Exception as e:  # noqa: BLE001
        log.exception("grading failed for %s", assessment_id)
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            if a:
                a.status, a.error = "grading_failed", str(e)[:500]
                db.add(a)
                db.commit()


async def finalise_if_ready(assessment_id: int) -> None:
    """Completes the attempt once every written answer AND every defence follow-up is graded. Safe to call repeatedly."""
    lock = _LOCKS.setdefault(assessment_id, asyncio.Lock())
    async with lock:
        engine = get_engine()
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            if not a or a.status in ("graded", "failed", "generating", "ready"):
                return
            qs = list(db.exec(select(Question).where(Question.assessment_id == assessment_id).order_by(Question.position)).all())
            grades = {g.question_id: g for g in db.exec(select(Grade).where(Grade.question_id.in_([q.id for q in qs]))).all()}
            items = list(db.exec(select(DefenceItem).where(DefenceItem.assessment_id == assessment_id).order_by(DefenceItem.position)).all())
            if a.status in ("defence_prep",) or any(i.status == "pending" for i in items):
                return  # student still has follow-ups to answer
            written_missing = len(grades) < len(qs)
            if written_missing:
                gerr = (a.settings or {}).get("grading_error")
                if gerr and a.status != "grading_failed":
                    a.status, a.error = "grading_failed", gerr
                    db.add(a)
                    db.commit()
                return
            if any(not i.graded for i in items):
                return
            answers = {x.question_id: x.content for x in db.exec(select(Answer).where(Answer.question_id.in_([q.id for q in qs]))).all()}
            report = compute_report(a, qs, grades, answers, items)
            subj = db.get(Subject, a.subject_id)
            rows = [{"q": q.position, "topic": q.topic, "score": effective_score(grades[q.id]), "max": q.marks,
                     "mistakes": grades[q.id].detail.get("mistakes", [])[:3], "feedback": (grades[q.id].detail.get("critical_feedback") or "")[:300]} for q in qs]
            rows += [{"followup_for_q": next((q.position for q in qs if q.id == i.question_id), None), "score": i.score, "max": i.marks, "status": i.status,
                      "feedback": (i.detail.get("critical_feedback") or "")[:200]} for i in items]
            subject_name, type_name = subj.name, get_type(a.type_key).name
        try:
            summ, _ = await ask_json(task="summary", system=SUMMARY_SYSTEM, prompt=build_summary_prompt(subject=subject_name, atype=type_name, rows=rows),
                                     schema=SummaryOut, purpose="grade", max_tokens=1500)
            report.update(summ.model_dump())
        except Exception:  # noqa: BLE001 - nice-to-have; grades stand without it
            log.exception("summary failed")
            report.update({"overall_comment": "", "priorities": [], "patterns": []})
        with Session(engine) as db:
            a = db.get(Assessment, assessment_id)
            a.report, a.status, a.error = report, "graded", ""
            a.total, a.max_total, a.band = report["total"], report["max_total"], report["band"]
            is_retest = a.mode == "retest"
            db.add(a)
            if a.mode == "verified":
                from .review import enqueue_oral
                enqueue_oral(db, a)
            for q in qs:  # item statistics for the question bank
                if q.bank_item_id and q.id in grades and q.marks:
                    bi = db.get(BankItem, q.bank_item_id)
                    if bi:
                        bi.score_sum += effective_score(grades[q.id]) / q.marks
                        db.add(bi)
            db.commit()
        if not is_retest:  # feedback-uptake step: plan + fresh re-try on the weakest point
            from .scheduler import spawn
            from .uptake import prepare_uptake
            spawn(prepare_uptake(assessment_id))
    _LOCKS.pop(assessment_id, None)


def compute_report(a: Assessment, qs: list[Question], grades: dict[int, Grade], answers: dict[int, dict], items: list[DefenceItem] | None = None) -> dict:
    items = items or []
    written = sum(effective_score(grades[q.id]) for q in qs)
    d_score = sum((i.score or 0) for i in items)
    total = round(written + d_score, 2)
    max_total = round(sum(q.marks for q in qs) + sum(i.marks for i in items), 2)
    pct = round(100 * total / max_total, 1) if max_total else 0.0
    by_topic: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for q in qs:
        by_topic[q.topic or "General"][0] += effective_score(grades[q.id])
        by_topic[q.topic or "General"][1] += q.marks
    report = {
        "total": total, "max_total": max_total, "percent": pct, "band": band(pct),
        "written_total": round(written, 2), "written_max": round(sum(q.marks for q in qs), 2),
        "topics": [{"topic": t, "score": round(v[0], 2), "max": v[1], "percent": round(100 * v[0] / v[1], 1) if v[1] else 0} for t, v in by_topic.items()],
        "flagged": sum(1 for g in grades.values() if g.flagged) + sum(1 for i in items if i.status == "answered" and i.confidence < LOW_CONFIDENCE),
    }
    if items:
        probed = {i.question_id for i in items}
        w_score = sum(effective_score(grades[q.id]) for q in qs if q.id in probed)
        w_max = sum(q.marks for q in qs if q.id in probed)
        w_pct = 100 * w_score / w_max if w_max else 0
        d_max = sum(i.marks for i in items)
        d_pct = 100 * d_score / d_max if d_max else 0
        gap = round(d_pct - w_pct, 1)
        concern = w_pct >= 60 and gap <= -30
        report["defence"] = {
            "items": len(items), "score": round(d_score, 2), "max": round(d_max, 2), "percent": round(d_pct, 1),
            "written_percent_on_probed": round(w_pct, 1), "gap": gap, "concern": concern,
            "timed_out": sum(1 for i in items if i.status == "timeout"),
            "note": ("Defence was much weaker than the written answers on the same questions: faculty review (a short oral check) is recommended."
                     if concern else "Defence is consistent with the written answers." if gap > -30 else "Both written and defence performance were low."),
        }
        if concern:
            report["flagged"] += 1
    if a.type_key == "calibrated_mcq":
        cal = []
        for q in qs:
            c = answers.get(q.id, {})
            if c.get("choice"):
                cal.append((int(c.get("confidence") or 50), bool(grades[q.id].detail.get("correct"))))
        report["calibration"] = calibration_profile(cal)
    return report
