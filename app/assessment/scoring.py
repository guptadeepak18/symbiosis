"""All score arithmetic lives here, in code - the model's maths is never trusted."""
from __future__ import annotations

import itertools
import re

from .schemas import CriterionGrade, GradeOut, RubricItem

BANDS = [(80, "Distinction"), (65, "Merit"), (50, "Pass"), (0, "Needs improvement")]


def band(pct: float) -> str:
    for floor, name in BANDS:
        if pct >= floor:
            return name
    return BANDS[-1][1]


def calibrated_fraction(correct: bool, confidence: int | float | None) -> float:
    """Fraction of marks for a confidence-rated MCQ (4 options -> confidence 25..100).

    Correct: 60% for being right + 40% scaled by how confident (1-(1-p)^2): 25% conf -> 0.775, 100% -> 1.0
    Wrong:   up to 20% for being appropriately unsure: 25% conf -> 0.20, 100% -> 0.0
    """
    p = 0.5 if confidence is None else min(1.0, max(0.25, float(confidence) / 100.0))
    if correct:
        return 0.6 + 0.4 * (1 - (1 - p) ** 2)
    return 0.2 * (1 - p) / 0.75


def calibration_profile(items: list[tuple[int, bool]]) -> dict:
    """items = [(confidence_percent, was_correct)]."""
    if not items:
        return {}
    mean_conf = sum(c for c, _ in items) / len(items)
    acc = 100 * sum(1 for _, ok in items if ok) / len(items)
    bias = mean_conf - acc
    if bias > 10:
        label = "Overconfident: you were more sure than your accuracy justified."
    elif bias < -10:
        label = "Underconfident: you knew more than you gave yourself credit for."
    else:
        label = "Well calibrated: your confidence tracked your accuracy."
    return {"mean_confidence": round(mean_conf, 1), "accuracy": round(acc, 1), "bias": round(bias, 1), "label": label,
            "n": len(items)}


def normalise_rubric(rubric: list[RubricItem], marks: float) -> list[RubricItem]:
    """Scale criteria so they sum exactly to marks."""
    total = sum(r.max_marks for r in rubric)
    if not rubric or total <= 0:
        return [
            RubricItem(criterion="Accuracy and understanding", max_marks=round(marks * 0.5, 2), descriptor="Correct use of concepts"),
            RubricItem(criterion="Analysis and reasoning", max_marks=round(marks * 0.3, 2), descriptor="Depth and logic"),
            RubricItem(criterion="Clarity and structure", max_marks=round(marks - round(marks * 0.5, 2) - round(marks * 0.3, 2), 2), descriptor="Communication"),
        ]
    out, running = [], 0.0
    for i, r in enumerate(rubric):
        m = round(r.max_marks * marks / total, 2) if i < len(rubric) - 1 else round(marks - running, 2)
        running += m
        out.append(RubricItem(criterion=r.criterion, max_marks=m, descriptor=r.descriptor))
    return out


def finalise_grade(out: GradeOut, rubric: list[dict], marks: float) -> tuple[float, list[CriterionGrade]]:
    """Clamp each criterion to its rubric max and sum. Returns (score, cleaned criteria)."""
    maxes = {r["criterion"].strip().lower(): float(r["max_marks"]) for r in rubric}
    order = [r["criterion"] for r in rubric]
    seen: dict[str, CriterionGrade] = {}
    for c in out.criteria:
        key = c.criterion.strip().lower()
        if key not in maxes:
            # fuzzy: match by position/containment
            match = next((k for k in maxes if k in key or key in k), None)
            if match is None:
                continue
            key = match
        mx = maxes[key]
        sc = min(max(float(c.score), 0.0), mx)
        seen[key] = CriterionGrade(criterion=next(o for o in order if o.strip().lower() == key), score=round(sc, 2),
                                   max=mx, evidence=c.evidence, comment=c.comment)
    cleaned = []
    for o in order:  # criteria the model skipped score zero
        k = o.strip().lower()
        cleaned.append(seen.get(k) or CriterionGrade(criterion=o, score=0, max=maxes[k], comment="Not assessed."))
    score = round(min(sum(c.score for c in cleaned), marks), 2)
    return score, cleaned


def numeric_match(value_text: str, correct: float | None, tol_pct: float) -> bool | None:
    if correct is None:
        return None
    m = re.search(r"-?\d[\d,]*\.?\d*", str(value_text).replace("%", ""))
    if not m:
        return False
    try:
        v = float(m.group(0).replace(",", ""))
    except ValueError:
        return False
    if correct == 0:
        return abs(v) < 1e-9
    return abs(v - correct) / abs(correct) * 100 <= max(tol_pct, 0)


def quadratic_weighted_kappa(a: list[int], b: list[int], k: int) -> float | None:
    """Agreement between two raters on k ordered categories (0..k-1), penalising big disagreements more. 1 = perfect, 0 = chance."""
    n = len(a)
    if n == 0 or n != len(b) or k < 2:
        return None
    obs = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x][y] += 1
    ha = [sum(row) for row in obs]
    hb = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * obs[i][j]
            den += w * ha[i] * hb[j] / n
    if den == 0:
        return 1.0 if num == 0 else 0.0
    return round(1 - num / den, 4)


def kendall_tau(student: list[str], expert: list[str]) -> float | None:
    if sorted(student) != sorted(expert) or len(expert) < 2:
        return None
    pos = {x: i for i, x in enumerate(student)}
    conc = disc = 0
    for a, b in itertools.combinations(expert, 2):
        if pos[a] < pos[b]:
            conc += 1
        else:
            disc += 1
    return round((conc - disc) / (conc + disc), 2)


def word_count(text: str) -> int:
    return len(re.findall(r"\b\w[\w'-]*\b", text or ""))
