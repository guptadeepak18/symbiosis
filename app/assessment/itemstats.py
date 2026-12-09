"""Item analysis for question-bank items after use: difficulty, discrimination, distractor performance, student reports.
Bad items are flagged, and the clearly bad ones are pulled from circulation (status 'review') pending a faculty decision."""
from __future__ import annotations

import math
from collections import Counter

from sqlmodel import Session, select

from ..config import get_settings
from ..models import Answer, Assessment, BankItem, Grade, Question
from .grader import effective_score

TOO_EASY = 0.95
TOO_HARD = 0.15
LOW_DISC = 0.10
NEG_DISC = -0.10
DEAD_DISTRACTOR = 0.05
REPORTS_TO_PULL = 3
CHOICE_FMTS = ("single_choice", "choice_confidence", "choice_reason")


def pearson(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3 or n != len(y):
        return None
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    if sx == 0 or sy == 0:
        return None
    return round(sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy), 3)


def judge(stats: dict, min_n: int) -> tuple[list[str], bool]:
    """stats: n, difficulty (0-1), discrimination, reports, dead_distractors. -> (flags, pull). Pure, thresholded and explainable."""
    flags: list[str] = []
    n, p, d = stats["n"], stats["difficulty"], stats["discrimination"]
    if n >= min_n:
        if p is not None and p >= TOO_EASY:
            flags.append(f"Too easy: {round(100 * p)}% average score")
        if p is not None and p <= TOO_HARD:
            flags.append(f"Too hard: {round(100 * p)}% average score")
        if d is not None and d < NEG_DISC:
            flags.append(f"Negative discrimination ({d}): stronger students score lower on it - the key or wording may be wrong")
        elif d is not None and d < LOW_DISC:
            flags.append(f"Weak discrimination ({d}): it barely separates stronger from weaker students")
        for opt in stats.get("dead_distractors", []):
            flags.append(f"Distractor {opt} is almost never chosen")
    if stats["reports"] >= REPORTS_TO_PULL:
        flags.append(f"{stats['reports']} students reported a problem")
    pull = (n >= max(min_n, 20) and d is not None and d < NEG_DISC) or stats["reports"] >= REPORTS_TO_PULL
    return flags, pull


def analyse_subject(session: Session, subject_id: int, apply: bool = False) -> list[dict]:
    min_n = get_settings().item_min_attempts
    out = []
    items = session.exec(select(BankItem).where(BankItem.subject_id == subject_id, BankItem.times_used > 0)).all()
    for it in items:
        qs = session.exec(select(Question).join(Assessment, Question.assessment_id == Assessment.id)
                          .where(Question.bank_item_id == it.id, Assessment.status == "graded")).all()
        fr, rest, choices = [], [], []
        for q in qs:
            g = session.exec(select(Grade).where(Grade.question_id == q.id)).first()
            if not g or not q.marks:
                continue
            frac = effective_score(g) / q.marks
            siblings = session.exec(select(Question).where(Question.assessment_id == q.assessment_id, Question.id != q.id)).all()
            sg = {x.question_id: x for x in session.exec(select(Grade).where(Grade.question_id.in_([s.id for s in siblings] or [0]))).all()}
            tot_max = sum(s.marks for s in siblings if s.id in sg)
            if tot_max > 0:
                fr.append(frac)
                rest.append(sum(effective_score(sg[s.id]) for s in siblings if s.id in sg) / tot_max)
            if q.fmt in CHOICE_FMTS:
                a = session.exec(select(Answer).where(Answer.question_id == q.id)).first()
                if a and a.content.get("choice"):
                    choices.append(a.content["choice"])
        n = len(fr)
        dead = []
        if choices and len(choices) >= max(min_n, 20):
            opts = [o["id"] for o in it.payload.get("options", [])]
            cnt = Counter(choices)
            dead = [o for o in opts if o != it.payload.get("correct_option") and cnt.get(o, 0) / len(choices) < DEAD_DISTRACTOR]
        stats = {"n": n, "difficulty": round(sum(fr) / n, 3) if n else None, "discrimination": pearson(fr, rest) if n >= min_n else None,
                 "reports": it.reports, "dead_distractors": dead}
        flags, pull = judge(stats, min_n)
        if choices:
            stats["choice_share"] = {k: round(v / len(choices), 3) for k, v in sorted(Counter(choices).items())}
        row = {"item_id": it.id, "type_key": it.type_key, "prompt": it.payload.get("prompt", "")[:160], "status": it.status, "flags": flags, "pull": pull, **stats}
        if apply:
            it.flags = flags
            if pull and it.status == "approved":
                it.status = "review"
                row["status"] = "review"
                row["pulled"] = True
            session.add(it)
        out.append(row)
    if apply:
        session.commit()
    return sorted(out, key=lambda r: (-len(r["flags"]), -r["n"]))
