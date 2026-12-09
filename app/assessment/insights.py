"""Faculty payoff (Phase B): class mastery heat-map, misconception themes ("62% of the batch..."), re-teach list, students needing help, uptake stats.
All counts and percentages are computed here in code; the AI only clusters free-text mistake notes into themes."""
from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from datetime import timedelta

from sqlmodel import Session, select

from ..ai.service import ask_json
from ..models import Assessment, Grade, MisconceptionDigest, Question, Subject, SyllabusTopic, UptakeLoop, User, utcnow
from .grader import effective_score
from .mastery import PASS_PCT, STATUS_ORDER, mastery_map, match_topic
from .prompts import DIGEST_SYSTEM, build_digest_prompt
from .schemas import DigestOut

log = logging.getLogger("symbiosis.insights")
MAX_NOTES = 300


def _scope_attempts(session: Session, subject_id: int, schedule_id: int | None) -> list[Assessment]:
    q = select(Assessment).where(Assessment.subject_id == subject_id, Assessment.status == "graded")
    if schedule_id:
        q = q.where(Assessment.schedule_id == schedule_id)
    return list(session.exec(q).all())


def collect_notes(session: Session, attempts: list[Assessment]) -> list[dict]:
    """One note per (question, recorded mistake) with the student it came from."""
    notes: list[dict] = []
    for a in attempts:
        qs = session.exec(select(Question).where(Question.assessment_id == a.id)).all()
        grades = {g.question_id: g for g in session.exec(select(Grade).where(Grade.question_id.in_([q.id for q in qs]))).all()} if qs else {}
        for q in qs:
            g = grades.get(q.id)
            if not g or not q.marks or 100 * effective_score(g) / q.marks >= PASS_PCT:
                continue
            d = g.detail or {}
            texts = [m for m in (d.get("mistakes") or []) if m and m.strip().lower() != "unanswered"]
            if not texts and g.auto:  # auto-graded: the wrong option's stored misconception
                fb = (d.get("option_feedback") or {}).get(d.get("chosen") or "")
                if fb:
                    texts = [fb]
            for t in texts[:3]:
                notes.append({"student_id": a.student_id, "topic": q.topic, "text": t, "question_id": q.id})
    return notes


async def build_digest(session: Session, subject_id: int, schedule_id: int | None, force: bool = False) -> MisconceptionDigest:
    attempts = _scope_attempts(session, subject_id, schedule_id)
    notes = collect_notes(session, attempts)[-MAX_NOTES:]
    for i, n in enumerate(notes, 1):
        n["id"] = i
    n_students = len({a.student_id for a in attempts})
    h = hashlib.sha256(json.dumps([(n["student_id"], n["topic"], n["text"]) for n in notes]).encode()).hexdigest()[:16]
    cached = session.exec(select(MisconceptionDigest).where(MisconceptionDigest.subject_id == subject_id, MisconceptionDigest.schedule_id == schedule_id)
                          .order_by(MisconceptionDigest.id.desc())).first()
    if cached and cached.input_hash == h and not force:
        return cached
    themes: list[dict] = []
    if notes:
        subject = session.get(Subject, subject_id).name
        out, _ = await ask_json(task="digest", system=DIGEST_SYSTEM, prompt=build_digest_prompt(subject=subject, notes=notes), schema=DigestOut, purpose="grade",
                                max_tokens=3000, meta={"ids": [n["id"] for n in notes], "topics": sorted({n["topic"] for n in notes})})
        by_id = {n["id"]: n for n in notes}
        for t in out.themes[:8]:
            ids = [i for i in dict.fromkeys(t.evidence_ids) if i in by_id]  # drop invented ids
            students = {by_id[i]["student_id"] for i in ids}
            if not students:
                continue
            themes.append({"theme": t.theme, "explanation": t.explanation, "topic": t.topic, "reteach": t.reteach, "n_students": len(students),
                           "share_pct": round(100 * len(students) / n_students) if n_students else 0, "examples": [by_id[i]["text"] for i in ids[:3]]})
        themes.sort(key=lambda x: -x["share_pct"])
    row = MisconceptionDigest(subject_id=subject_id, schedule_id=schedule_id, input_hash=h, themes=themes, n_students=n_students, n_evidence=len(notes))
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def class_overview(session: Session, subject_id: int, schedule_id: int | None = None) -> dict:
    """Heat-map data: topics with average latest result, spread of mastery states, plus the students who need help."""
    from ..models import TestSchedule  # noqa: F401
    topics = list(session.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == subject_id).order_by(SyllabusTopic.unit_no)).all())
    scope = _scope_attempts(session, subject_id, schedule_id)
    students = {u.id: u for u in session.exec(select(User).where(User.id.in_({a.student_id for a in scope} or {0}))).all()}
    if not schedule_id:  # whole-subject view: include every student who has any graded work
        pass
    per_topic: dict[int, dict] = {t.id: {"topic_id": t.id, "unit_no": t.unit_no, "title": t.title, "students": 0, "avg": None, "below_50": 0, "states": defaultdict(int)} for t in topics}
    sums: dict[int, list[float]] = defaultdict(list)
    weak_students = []
    for sid, u in students.items():
        m = mastery_map(session, sid, subject_id)
        weak_topics, overdue = [], 0
        for r in m["topics"]:
            if r["status"] == "not_started":
                continue
            pt = per_topic[r["topic_id"]]
            pt["students"] += 1
            pt["states"][r["status"]] += 1
            sums[r["topic_id"]].append(r["latest_percent"])
            if r["latest_percent"] < 50:
                pt["below_50"] += 1
            if r["status"] == "weak":
                weak_topics.append(r["title"])
            if r["due"]:
                overdue += 1
        graded = [r["latest_percent"] for r in m["topics"] if r["latest_percent"] is not None]
        avg = round(sum(graded) / len(graded), 1) if graded else None
        reasons = []
        if len(weak_topics) >= 2:
            reasons.append(f"{len(weak_topics)} weak topics: " + ", ".join(weak_topics[:3]))
        if avg is not None and avg < 50:
            reasons.append(f"average {avg}% across assessed topics")
        if overdue >= 3:
            reasons.append(f"{overdue} re-tests overdue")
        if reasons:
            weak_students.append({"student_id": sid, "name": u.name, "programme": u.programme, "year": u.year, "avg": avg, "reasons": reasons})
    topics_out = []
    for t in topics:
        pt = per_topic[t.id]
        vals = sums.get(t.id, [])
        pt["avg"] = round(sum(vals) / len(vals), 1) if vals else None
        pt["below_50_pct"] = round(100 * pt["below_50"] / pt["students"]) if pt["students"] else 0
        pt["states"] = dict(pt["states"])
        topics_out.append(pt)
    weak_students.sort(key=lambda s: (s["avg"] if s["avg"] is not None else 101))
    return {"subject_id": subject_id, "schedule_id": schedule_id, "n_students": len(students), "topics": topics_out, "students_needing_help": weak_students[:25]}


def uptake_stats(session: Session, subject_id: int, schedule_id: int | None = None) -> dict:
    q = select(UptakeLoop).where(UptakeLoop.subject_id == subject_id)
    loops = list(session.exec(q).all())
    if schedule_id:
        ids = {a.id for a in _scope_attempts(session, subject_id, schedule_id)}
        loops = [l for l in loops if l.assessment_id in ids]
    needing = [l for l in loops if l.status != "not_needed"]
    plans = [l for l in needing if l.plan_text]
    done = [l for l in needing if l.status == "graded"]
    gains = [(l.retry_percent or 0) - (l.original_percent or 0) for l in done]
    return {"results": len(loops), "with_weak_point": len(needing), "plan_written": len(plans), "retry_done": len(done),
            "plan_rate": round(100 * len(plans) / len(needing)) if needing else None, "retry_rate": round(100 * len(done) / len(needing)) if needing else None,
            "avg_improvement": round(sum(gains) / len(gains), 1) if gains else None,
            "improved_pct": round(100 * sum(1 for g in gains if g > 0) / len(gains)) if gains else None}
