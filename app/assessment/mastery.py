"""Learning loop (Phase B): per-topic mastery map, spaced re-test scheduling and the predict-your-score calibration trend.

Mastery is deliberately hard to fake. A topic is *mastered* only when the student has passed it on different days (first and last pass
>= MIN_GAP_DAYS apart), in different assessment formats, at least once unassisted (a timed Verified test or a locked re-test), and the
most recent result is still a pass. All of it is derived from graded attempts - nothing here is typed in by anyone."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from ..models import Assessment, Grade, Question, Subject, SyllabusTopic, utcnow
from .grader import effective_score

PASS_PCT = 70.0
WEAK_PCT = 40.0
MIN_GAP_DAYS = 3
INTERVALS = [3, 7, 21]  # spaced re-test ladder, in days, indexed by passes so far
FAIL_RETRY_DAYS = 2
UNASSISTED = ("verified", "retest")

STATUS_ORDER = {"not_started": 0, "weak": 1, "developing": 2, "secure": 3, "mastered": 4}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def match_topic(q_topic: str, topics: list[SyllabusTopic]) -> SyllabusTopic | None:
    """Question.topic is free text written by the model; map it to a syllabus unit (exact, then containment, then unit number)."""
    n = norm(q_topic)
    if not n:
        return None
    for t in topics:
        if norm(t.title) == n:
            return t
    for t in topics:
        tn = norm(t.title)
        if tn and (tn in n or n in tn):
            return t
    m = re.search(r"unit\s*(\d+)", n)
    if m:
        return next((t for t in topics if t.unit_no == int(m.group(1))), None)
    return None


def assess_topic(evidence: list[dict], now: datetime | None = None) -> dict:
    """evidence: [{at: datetime, percent: float, type_key: str, mode: str}] -> status, reasons and when the next re-test is due."""
    now = now or utcnow()
    if not evidence:
        return {"status": "not_started", "due_at": None, "due": False, "passes": 0, "latest_percent": None, "reasons": ["Not assessed yet"]}
    ev = sorted(evidence, key=lambda e: e["at"])
    last = ev[-1]
    passes = [e for e in ev if e["percent"] >= PASS_PCT]
    unassisted_pass = any(e["mode"] in UNASSISTED for e in passes)
    days = sorted({e["at"].date() for e in passes})
    span_ok = len(days) >= 2 and (days[-1] - days[0]).days >= MIN_GAP_DAYS
    formats_ok = len({e["type_key"] for e in passes}) >= 2
    latest_pass = last["percent"] >= PASS_PCT
    reasons: list[str] = []
    if latest_pass and span_ok and formats_ok and unassisted_pass:
        status = "mastered"
        reasons.append("Passed on different days, in different formats, including an unassisted attempt")
    elif last["percent"] < WEAK_PCT:
        status = "weak"
        reasons.append(f"Latest result {round(last['percent'])}%")
    elif latest_pass and (unassisted_pass or len(passes) >= 2):
        status = "secure"
        if not span_ok:
            reasons.append(f"Pass again at least {MIN_GAP_DAYS} days after the first to prove it sticks")
        if not formats_ok:
            reasons.append("Pass in a different assessment format")
        if not unassisted_pass:
            reasons.append("Pass once in a timed Verified test or a re-test")
    else:
        status = "developing"
        reasons.append("Latest result " + f"{round(last['percent'])}%" + (", below the pass mark" if not latest_pass else "; one more independent pass needed"))
    if latest_pass:
        gap = INTERVALS[min(max(len(passes) - 1, 0), len(INTERVALS) - 1)]
    else:
        gap = FAIL_RETRY_DAYS
    due_at = last["at"] + timedelta(days=gap)
    return {"status": status, "due_at": due_at, "due": now >= due_at, "passes": len(passes), "latest_percent": round(last["percent"], 1),
            "evidence_count": len(ev), "formats": sorted({e["type_key"] for e in ev}), "reasons": reasons}


def student_evidence(session: Session, student_id: int, subject_id: int) -> tuple[list[SyllabusTopic], dict[int, list[dict]]]:
    topics = list(session.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == subject_id).order_by(SyllabusTopic.unit_no)).all())
    by_topic: dict[int, list[dict]] = defaultdict(list)
    attempts = session.exec(select(Assessment).where(Assessment.student_id == student_id, Assessment.subject_id == subject_id, Assessment.status == "graded")).all()
    for a in attempts:
        qs = session.exec(select(Question).where(Question.assessment_id == a.id)).all()
        grades = {g.question_id: g for g in session.exec(select(Grade).where(Grade.question_id.in_([q.id for q in qs]))).all()} if qs else {}
        agg: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for q in qs:
            t = match_topic(q.topic, topics)
            g = grades.get(q.id)
            if t is None or g is None or not q.marks:
                continue
            agg[t.id][0] += effective_score(g)
            agg[t.id][1] += q.marks
        for tid, (sc, mx) in agg.items():
            if mx > 0:
                by_topic[tid].append({"at": a.submitted_at or a.created_at, "percent": 100 * sc / mx, "type_key": a.type_key, "mode": a.mode, "assessment_id": a.id})
    return topics, by_topic


def mastery_map(session: Session, student_id: int, subject_id: int, now: datetime | None = None) -> dict:
    topics, by_topic = student_evidence(session, student_id, subject_id)
    rows = []
    for t in topics:
        info = assess_topic(by_topic.get(t.id, []), now)
        rows.append({"topic_id": t.id, "unit_no": t.unit_no, "title": t.title, **info, "due_at": info["due_at"].isoformat() if info["due_at"] else None})
    counts = defaultdict(int)
    for r in rows:
        counts[r["status"]] += 1
    return {"subject_id": subject_id, "topics": rows, "counts": dict(counts), "due_count": sum(1 for r in rows if r["due"] and r["status"] != "not_started")}


def due_topic_ids(m: dict, limit: int = 3) -> list[int]:
    """Topics to put in the next re-test: due ones first, weakest then most overdue."""
    due = [r for r in m["topics"] if r["due"] and r["status"] != "not_started"]
    due.sort(key=lambda r: (STATUS_ORDER[r["status"]], r["due_at"] or ""))
    return [r["topic_id"] for r in due[:limit]]


def pick_retest_type(session: Session, subject: Subject, student_id: int, topic_ids: list[int], exclude_fmt_families: tuple[str, ...] = ()) -> str:
    """Rotate formats: prefer an assessment type the student has not yet used on these topics, so mastery can't be one trick."""
    from .types import TYPES
    topics, by_topic = student_evidence(session, student_id, subject.id)
    used: dict[str, int] = defaultdict(int)
    for tid in topic_ids:
        for e in by_topic.get(tid, []):
            used[e["type_key"]] += 1
    # keep retests short and self-contained: skip multi-part / planned formats
    cands = [t for t in TYPES.values() if t.available and t.key not in (subject.disabled_types or []) and t.default_count <= 6
             and t.category != "planned" and t.fmt not in exclude_fmt_families]
    if not cands:
        cands = [t for t in TYPES.values() if t.available and t.key not in (subject.disabled_types or [])]
    cands.sort(key=lambda t: (used.get(t.key, 0), t.key))
    return cands[0].key


# ---------------- predict-your-score calibration ----------------
def calibration_trend(session: Session, student_id: int, subject_id: int | None = None) -> dict:
    q = select(Assessment).where(Assessment.student_id == student_id, Assessment.status == "graded", Assessment.predicted_percent.is_not(None))
    if subject_id:
        q = q.where(Assessment.subject_id == subject_id)
    rows = session.exec(q.order_by(Assessment.id)).all()
    pts = []
    for a in rows:
        actual = a.report.get("percent") if a.report else None
        if actual is None and a.max_total:
            actual = 100 * (a.total or 0) / a.max_total
        if actual is None:
            continue
        pts.append({"assessment_id": a.id, "date": (a.submitted_at or a.created_at).date().isoformat(), "title": a.title, "predicted": round(a.predicted_percent, 1),
                    "actual": round(actual, 1), "gap": round(a.predicted_percent - actual, 1)})
    out = {"points": pts, "n": len(pts)}
    if pts:
        mean_gap = sum(p["gap"] for p in pts) / len(pts)
        mae = sum(abs(p["gap"]) for p in pts) / len(pts)
        recent = pts[-3:]
        out.update(mean_gap=round(mean_gap, 1), mean_abs_gap=round(mae, 1), recent_abs_gap=round(sum(abs(p["gap"]) for p in recent) / len(recent), 1))
        if len(pts) < 3:
            out["label"] = "Keep predicting before you submit - a pattern shows after 3 attempts."
        elif mean_gap > 10:
            out["label"] = f"Over-confident: on average you forecast {round(mean_gap)} points higher than you scored. Check your answers against the key before you submit."
        elif mean_gap < -10:
            out["label"] = f"Under-confident: you typically score {round(-mean_gap)} points above your forecast. Trust your preparation more."
        else:
            out["label"] = "Well calibrated: your forecasts track your results."
    return out
