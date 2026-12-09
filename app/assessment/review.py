"""Human review layer: oral-check queue (flagged + random sample), supervised-anchor comparison, mark recomputation after a human decision."""
from __future__ import annotations

import hashlib

from sqlmodel import Session, select

from ..config import get_settings
from ..models import Answer, Assessment, DefenceItem, Grade, OralCheck, Question, TestSchedule, User, utcnow
from .grader import compute_report
from .integrity import integrity_summary
from .scoring import band


def refresh_report(session: Session, a: Assessment) -> bool:
    """Recompute totals/report after a grade changed, keeping the AI-written narrative. False if some questions are still ungraded."""
    qs = session.exec(select(Question).where(Question.assessment_id == a.id).order_by(Question.position)).all()
    grades = {x.question_id: x for x in session.exec(select(Grade).where(Grade.question_id.in_([x.id for x in qs] or [0]))).all()}
    if len(grades) != len(qs):
        return False
    answers = {x.question_id: x.content for x in session.exec(select(Answer).where(Answer.question_id.in_([x.id for x in qs] or [0]))).all()}
    items = list(session.exec(select(DefenceItem).where(DefenceItem.assessment_id == a.id).order_by(DefenceItem.position)).all())
    fresh = compute_report(a, qs, grades, answers, items)
    keep = {k: v for k, v in (a.report or {}).items() if k in ("overall_comment", "priorities", "patterns", "oral_adjustment")}
    a.report = {**keep, **fresh}
    a.total, a.max_total, a.band = fresh["total"], fresh["max_total"], fresh["band"]
    session.add(a)
    session.commit()
    return True


# ---------------- oral-check queue ----------------
def sampled(assessment_id: int, pct: int) -> bool:
    """Deterministic random sample: the same attempt always gives the same answer, so retries can't re-roll it."""
    h = int(hashlib.sha256(f"oral:{assessment_id}".encode()).hexdigest()[:8], 16)
    return h % 100 < pct


def oral_reasons(session: Session, a: Assessment) -> list[str]:
    rep = a.report or {}
    reasons: list[str] = []
    d = rep.get("defence") or {}
    if d.get("concern"):
        reasons.append("Follow-up answers were much weaker than the written answers")
    if (rep.get("flagged") or 0) >= 2:
        reasons.append(f"{rep['flagged']} low-confidence or flagged marks")
    flags = integrity_summary(session, a).get("flags", [])
    if len(flags) >= 2:
        reasons.append(f"{len(flags)} process signals (e.g. {flags[0][:80]})")
    if sampled(a.id, get_settings().oral_sample_pct):
        reasons.append("Random audit sample")
    return reasons


def enqueue_oral(session: Session, a: Assessment, extra_reason: str | None = None) -> OralCheck | None:
    existing = session.exec(select(OralCheck).where(OralCheck.assessment_id == a.id)).first()
    reasons = ([extra_reason] if extra_reason else []) or oral_reasons(session, a)
    if existing:
        if extra_reason and extra_reason not in existing.reasons and existing.status == "pending":
            existing.reasons = [*existing.reasons, extra_reason]
            session.add(existing)
        return existing
    if not reasons:
        return None
    oc = OralCheck(assessment_id=a.id, student_id=a.student_id, subject_id=a.subject_id, reasons=reasons)
    session.add(oc)
    return oc


def complete_oral(session: Session, oc: OralCheck, user: User, outcome: str, notes: str, adjusted_percent: float | None) -> OralCheck:
    a = session.get(Assessment, oc.assessment_id)
    oc.outcome, oc.notes, oc.status, oc.done_by, oc.done_at = outcome, notes.strip(), "done", user.id, utcnow()
    if outcome == "adjusted" and adjusted_percent is not None and a and a.max_total:
        oc.old_total = a.total
        oc.new_total = round(a.max_total * adjusted_percent / 100, 2)
        a.total, a.band = oc.new_total, band(adjusted_percent)
        a.report = {**(a.report or {}), "total": a.total, "percent": round(adjusted_percent, 1), "band": a.band,
                    "oral_adjustment": {"from": oc.old_total, "to": oc.new_total, "notes": oc.notes[:300], "at": utcnow().isoformat()}}
        session.add(a)
    session.add(oc)
    session.commit()
    return oc


# ---------------- supervised anchor ----------------
def _pct(a: Assessment) -> float | None:
    if a.report and a.report.get("percent") is not None:
        return float(a.report["percent"])
    return round(100 * (a.total or 0) / a.max_total, 1) if a.max_total else None


def anchor_gaps(session: Session, subject_id: int) -> list[dict]:
    """Per student: unsupervised scored work (non-supervised Verified tests and re-tests) vs invigilated anchor sessions. A large positive gap is a flag."""
    gap_pp = get_settings().anchor_gap_pp
    sup = {s.id for s in session.exec(select(TestSchedule).where(TestSchedule.subject_id == subject_id, TestSchedule.supervised == True)).all()}  # noqa: E712
    if not sup:
        return []
    rows: dict[int, dict] = {}
    for a in session.exec(select(Assessment).where(Assessment.subject_id == subject_id, Assessment.status == "graded")).all():
        p = _pct(a)
        if p is None:
            continue
        r = rows.setdefault(a.student_id, {"student_id": a.student_id, "anchor": [], "unsup": [], "last_unsup": None})
        if a.schedule_id in sup:
            r["anchor"].append(p)
        elif a.mode in ("verified", "retest"):
            r["unsup"].append(p)
            r["last_unsup"] = max(r["last_unsup"] or 0, a.id)
    out = []
    for sid, r in rows.items():
        if not r["anchor"]:
            continue
        u = session.get(User, sid)
        an, un = sum(r["anchor"]) / len(r["anchor"]), (sum(r["unsup"]) / len(r["unsup"]) if r["unsup"] else None)
        gap = round(un - an, 1) if un is not None else None
        out.append({"student_id": sid, "name": u.name if u else "", "programme": u.programme if u else "", "year": u.year if u else None,
                    "anchor_pct": round(an, 1), "unsupervised_pct": round(un, 1) if un is not None else None, "gap": gap, "n_anchor": len(r["anchor"]), "n_unsupervised": len(r["unsup"]),
                    "flag": bool(gap is not None and gap >= gap_pp and len(r["unsup"]) >= 2), "latest_unsupervised_id": r["last_unsup"]})
    return sorted(out, key=lambda x: (not x["flag"], -(x["gap"] or -999)))
