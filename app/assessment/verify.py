"""Blind solver + critic: an independent (Opus-class) pass that checks AI-written questions before students see them."""
from __future__ import annotations

import logging
import re

from ..ai.base import AIError
from ..ai.service import ask_json
from ..config import get_settings
from .prompts import VERIFY_CRITIC_SYSTEM, VERIFY_SOLVE_SYSTEM, build_critic_prompt, build_solver_prompt
from .schemas import CriticOut, GenQuestion, SolverOut
from .scoring import kendall_tau, numeric_match
from .types import CHOICE_CONFIDENCE, CHOICE_REASON, NUMERIC, RANKING, SINGLE_CHOICE

log = logging.getLogger("symbiosis.verify")
CHOICE = {SINGLE_CHOICE, CHOICE_CONFIDENCE, CHOICE_REASON}


def _key_text(q: GenQuestion, fmt: str) -> str:
    if fmt in CHOICE:
        return f"Correct option {q.correct_option}. {q.answer_key} Option notes: {q.option_feedback}"
    if fmt == NUMERIC:
        return f"Final value {q.correct_value} {q.unit} (tolerance {q.tolerance_pct}%). {q.answer_key}"
    if fmt == RANKING:
        return f"Expert order {q.correct_order}. {q.answer_key}"
    return q.answer_key


def _rubric_text(q: GenQuestion) -> str:
    return "; ".join(f"{r.criterion} ({r.max_marks}): {r.descriptor}" for r in q.rubric) or "(none)"


async def verify_questions(*, qs: list[GenQuestion], fmt: str, subject_name: str, topic_titles: list[str]) -> list[dict]:
    """`qs` must be concrete (templates already instantiated). Returns one dict per question:
    {ok: True|False|None, severity, issues[], method}. ok=None means 'could not verify' (infrastructure problem)."""
    s = get_settings()
    n = len(qs)
    if not s.enable_verification or n == 0:
        return [{"ok": None, "skipped": True, "issues": [], "method": "disabled"} for _ in qs]
    shown = [{"fmt": fmt, "marks": q.marks, "exhibit": q.exhibit, "prompt": q.prompt, "options": [o.model_dump() for o in q.options],
              "items": [o.model_dump() for o in q.items]} for q in qs]
    meta = {"keys": [{"fmt": fmt, "correct_option": q.correct_option, "correct_value": q.correct_value, "correct_order": q.correct_order} for q in qs]}
    try:
        solved, _ = await ask_json(task="verify_solve", system=VERIFY_SOLVE_SYSTEM, purpose="verify", schema=SolverOut, max_tokens=6000,
                                   prompt=build_solver_prompt(subject=subject_name, topics=topic_titles, questions=shown), meta=meta)
    except AIError as e:
        log.warning("verification solve failed: %s", e)
        return [{"ok": None, "issues": [f"Verification unavailable: {e}"], "method": "error"} for _ in qs]
    sol = {x.q: x for x in solved.solutions}
    results: list[dict] = [{"ok": True, "severity": "none", "issues": [], "method": "solver"} for _ in qs]
    needs_critic: list[int] = []
    for i, q in enumerate(qs, 1):
        so, notes = sol.get(i), []
        if so is None:
            notes.append("The independent solver returned nothing for this question.")
        else:
            if not so.answerable:
                notes.append("Solver says essential information is missing.")
            if so.ambiguity.strip():
                notes.append(f"Solver reports ambiguity: {so.ambiguity.strip()}")
            if fmt in CHOICE:
                got = re.match(r"\s*([A-Ga-g])\b", so.answer or "")
                if not got or got.group(1).upper() != q.correct_option.upper():
                    notes.append(f"Mismatch: solver chose '{so.answer}', key says '{q.correct_option}'.")
            elif fmt == NUMERIC and numeric_match(so.answer, q.correct_value, q.tolerance_pct) is False:
                notes.append(f"Mismatch: solver got '{so.answer}', key says {q.correct_value}.")
            elif fmt == RANKING:
                ids = [x.strip() for x in re.split(r"[,\s>]+", so.answer or "") if x.strip()]
                tau = kendall_tau(ids, q.correct_order)
                if tau is not None and tau < 0:
                    notes.append(f"Solver ranking disagrees strongly with the key (tau {tau}).")
        results[i - 1]["_notes"] = notes
        if fmt not in CHOICE and fmt != NUMERIC or notes:
            needs_critic.append(i)  # written/ranking questions are always reviewed; objective ones only on a red flag
    if needs_critic:
        rows = [{"q": i, "fmt": fmt, "marks": qs[i - 1].marks, "exhibit": qs[i - 1].exhibit, "prompt": qs[i - 1].prompt,
                 "options": [o.model_dump() for o in qs[i - 1].options], "key": _key_text(qs[i - 1], fmt), "rubric": _rubric_text(qs[i - 1]),
                 "solver": (sol[i].answer if i in sol else "(none)"), "note": " ".join(results[i - 1]["_notes"])} for i in needs_critic]
        try:
            crit, _ = await ask_json(task="verify_critic", system=VERIFY_CRITIC_SYSTEM, purpose="verify", schema=CriticOut, max_tokens=5000,
                                     prompt=build_critic_prompt(subject=subject_name, topics=topic_titles, rows=rows),
                                     meta={"qs": needs_critic, "notes": {i: results[i - 1]["_notes"] for i in needs_critic}})
            verdicts = {v.q: v for v in crit.verdicts}
        except AIError as e:
            log.warning("verification critic failed: %s", e)
            verdicts = {}
            for i in needs_critic:
                results[i - 1].update(ok=None, issues=[f"Critic unavailable: {e}"], method="error")
        for i in needs_critic:
            v = verdicts.get(i)
            if v is None:
                if results[i - 1]["method"] != "error":
                    results[i - 1].update(ok=False, severity="major", issues=["Critic gave no verdict"], method="solver+critic")
                continue
            ok = v.ok and v.severity != "major"
            results[i - 1].update(ok=ok, severity=v.severity, issues=v.issues, method="solver+critic")
    for r in results:
        r.pop("_notes", None)
    return results
