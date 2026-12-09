"""Gold-set validation of the AI grader: faculty hand-mark a sample of answers, the grader marks the same answers blind,
and agreement (quadratic-weighted kappa + mean absolute error) decides whether the grader may be used for Verified tests.
The gate is tied to the grader's signature (prompt version + model) so any change invalidates the clearance until re-run."""
from __future__ import annotations

import asyncio
import logging

from sqlmodel import Session, select

from ..ai.service import get_provider, resolve_model
from ..config import get_settings
from ..db import get_engine
from ..models import Grade, GoldItem, GoldRun, Question, SubjectTypePolicy
from .generator import question_row
from .prompts import PROMPT_VERSION
from .schemas import GenQuestion
from .scoring import quadratic_weighted_kappa
from .types import TYPES, get_type

log = logging.getLogger("symbiosis.gold")
BINS = 5
MAX_GOLD_RUN = 80
ANCHOR_MIN_ITEMS = 6


def pct_bin(p: float) -> int:
    return max(0, min(BINS - 1, int(p / (100 / BINS))))


def agreement(pairs: list[tuple[float, float, float]]) -> dict:
    """pairs: (faculty_score, ai_score, max_marks). Percent-scale statistics. Pure."""
    if not pairs:
        return {"n": 0, "qwk": None, "mae_pct": None, "bias_pct": None}
    f = [100 * a / m for a, _, m in pairs]
    g = [100 * b / m for _, b, m in pairs]
    diffs = [y - x for x, y in zip(f, g)]
    return {"n": len(pairs), "qwk": quadratic_weighted_kappa([pct_bin(x) for x in f], [pct_bin(y) for y in g], BINS),
            "mae_pct": round(sum(abs(d) for d in diffs) / len(diffs), 2), "bias_pct": round(sum(diffs) / len(diffs), 2)}


def evaluate(stats: dict, n_required: int, qwk_min: float, mae_max: float) -> tuple[bool, str]:
    if stats["n"] < n_required:
        return False, f"Needs at least {n_required} hand-marked answers (has {stats['n']})"
    if stats["qwk"] is None or stats["qwk"] < qwk_min:
        return False, f"Agreement (kappa {stats['qwk']}) is below {qwk_min}"
    if stats["mae_pct"] > mae_max:
        return False, f"Average error ({stats['mae_pct']}% of marks) is above {mae_max}%"
    return True, "Grader agrees with faculty marking"


def anchors_from(items: list[dict], exclude_id: int | None = None) -> list[dict]:
    """Three calibration examples (lowest, middle, highest faculty score) - only once there are enough items. Pure."""
    pool = [i for i in items if i["id"] != exclude_id and i["answer"].strip()]
    if len(pool) < ANCHOR_MIN_ITEMS:
        return []
    pool.sort(key=lambda i: i["percent"])
    picks = [pool[0], pool[len(pool) // 2], pool[-1]]
    return [{"question": p["question"], "answer": p["answer"], "percent": p["percent"]} for p in picks]


def _item_dict(g: GoldItem) -> dict:
    mx = float(g.payload.get("marks") or 0) or 1.0
    return {"id": g.id, "question": g.payload.get("prompt", ""), "answer": g.answer_text, "percent": round(100 * g.faculty_score / mx)}


def load_anchors(session: Session, subject_id: int, type_key: str) -> list[dict]:
    items = [_item_dict(g) for g in session.exec(select(GoldItem).where(GoldItem.subject_id == subject_id, GoldItem.type_key == type_key)).all()]
    return anchors_from(items)


def configured_grade_model() -> str:
    s = get_settings()
    return resolve_model(get_provider(s.ai_provider), "grade")


def gate_applies(type_key: str) -> bool:
    """Only AI-marked prose is gold-validated; auto-keyed formats (choice, ranking...) are marked by code."""
    try:
        return get_type(type_key).fmt == "text"
    except KeyError:
        return False


def clearance(session: Session, subject_id: int, type_key: str) -> dict:
    """{cleared, reason, run} for one type. 'cleared' is False when the latest passing run was made with a different prompt version or model."""
    if not gate_applies(type_key):
        return {"cleared": True, "reason": "Not AI-marked prose", "run": None}
    runs = session.exec(select(GoldRun).where(GoldRun.subject_id == subject_id, GoldRun.type_key == type_key, GoldRun.status == "done").order_by(GoldRun.id.desc())).all()
    if not runs:
        return {"cleared": False, "reason": "Grader has not been validated against faculty marking yet", "run": None}
    r = runs[0]
    if not r.passed:
        return {"cleared": False, "reason": r.reason, "run": r}
    if r.prompt_version != PROMPT_VERSION or r.model != configured_grade_model():
        return {"cleared": False, "reason": "Grading prompt or model changed since the last validation; re-run the gold set", "run": r}
    return {"cleared": True, "reason": r.reason, "run": r}


def gate_problems(session: Session, subject_id: int, type_keys: list[str]) -> list[str]:
    """Types in the list that are gated for this subject but not currently cleared."""
    out = []
    for k in type_keys:
        pol = session.exec(select(SubjectTypePolicy).where(SubjectTypePolicy.subject_id == subject_id, SubjectTypePolicy.type_key == k)).first()
        if pol and pol.gate_required and gate_applies(k):
            c = clearance(session, subject_id, k)
            if not c["cleared"]:
                out.append(f"{get_type(k).name}: {c['reason']}")
    return out


def payload_question(g: GoldItem) -> Question:
    """In-memory Question for grading a gold answer exactly as a student's would be (never persisted)."""
    gq = GenQuestion.model_validate(g.payload)
    return question_row(0, 1, get_type(g.type_key).fmt, gq)


async def run_gold(run_id: int) -> None:
    from .grader import _grade_ai  # local: grader imports this module for anchors
    engine = get_engine()
    s = get_settings()
    try:
        with Session(engine) as db:
            run = db.get(GoldRun, run_id)
            atype = get_type(run.type_key)
            items = list(db.exec(select(GoldItem).where(GoldItem.subject_id == run.subject_id, GoldItem.type_key == run.type_key).order_by(GoldItem.id.desc()).limit(MAX_GOLD_RUN)).all())
            dicts = [_item_dict(g) for g in items]
            work = [(g.id, payload_question(g), g.answer_text, g.faculty_score) for g in items]
        dual = s.enable_dual_grading
        sem = asyncio.Semaphore(max(1, s.grading_concurrency))
        results: list[dict] = []

        async def one(gid, q, text, fscore):
            async with sem:
                try:
                    g: Grade = await _grade_ai(q, {"text": text}, atype.grading_guidance, dual, anchors_from(dicts, exclude_id=gid))
                    results.append({"gold_id": gid, "faculty": fscore, "ai": g.score, "max": q.marks, "confidence": g.confidence})
                except Exception as e:  # noqa: BLE001
                    log.warning("gold item %s failed: %s", gid, e)
                    results.append({"gold_id": gid, "error": str(e)[:200]})

        await asyncio.gather(*(one(*w) for w in work))
        ok = [r for r in results if "error" not in r]
        stats = agreement([(r["faculty"], r["ai"], r["max"]) for r in ok])
        passed, reason = evaluate(stats, s.gold_min_items, s.gold_qwk_min, s.gold_mae_max_pct)
        failed = len(results) - len(ok)
        if failed and failed / max(1, len(results)) > 0.2:
            passed, reason = False, f"{failed} of {len(results)} gold answers could not be graded"
        with Session(engine) as db:
            run = db.get(GoldRun, run_id)
            run.n, run.qwk, run.mae_pct, run.bias_pct, run.passed, run.reason = stats["n"], stats["qwk"], stats["mae_pct"], stats["bias_pct"], passed, reason
            run.prompt_version, run.model, run.dual, run.status = PROMPT_VERSION, configured_grade_model(), dual, "done"
            run.details = [{**r, "faculty_pct": round(100 * r["faculty"] / r["max"], 1), "ai_pct": round(100 * r["ai"] / r["max"], 1)} for r in ok]
            db.add(run)
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("gold run %s failed", run_id)
        with Session(engine) as db:
            run = db.get(GoldRun, run_id)
            if run:
                run.status, run.reason = "failed", str(e)[:300]
                db.add(run)
                db.commit()


# ---------------- ongoing audit: how often do faculty overrule the AI? ----------------
def grader_audit(session: Session, subject_id: int) -> list[dict]:
    from ..models import Assessment
    rows: dict[str, dict] = {}
    q = (select(Grade, Question, Assessment).join(Question, Grade.question_id == Question.id).join(Assessment, Question.assessment_id == Assessment.id)
         .where(Assessment.subject_id == subject_id, Grade.auto == False))  # noqa: E712 - AI-marked only
    for g, qu, a in session.exec(q).all():
        r = rows.setdefault(a.type_key, {"type_key": a.type_key, "graded": 0, "overridden": 0, "low_confidence": 0, "deltas": []})
        r["graded"] += 1
        r["low_confidence"] += 1 if g.flagged else 0
        if g.override_score is not None and qu.marks:
            r["overridden"] += 1
            r["deltas"].append(100 * (g.override_score - g.score) / qu.marks)
    out = []
    for r in rows.values():
        d = r.pop("deltas")
        r["override_rate"] = round(100 * r["overridden"] / r["graded"], 1) if r["graded"] else 0
        r["mean_override_pct"] = round(sum(d) / len(d), 1) if d else None  # positive = faculty mark higher than the AI's (AI too harsh)
        r["name"] = TYPES[r["type_key"]].name if r["type_key"] in TYPES else r["type_key"]
        out.append(r)
    return sorted(out, key=lambda r: -r["graded"])
