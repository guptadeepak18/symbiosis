"""Blueprint (learning outcomes + Bloom mix), coverage checks done in code, and course-pack grounding for question writing."""
from __future__ import annotations

import re
from collections import Counter

from sqlmodel import Session, select

from ..ai.service import ask_json
from ..models import BankItem, CoursePackDoc, LearningOutcome, Subject, SyllabusTopic
from .prompts import PROPOSE_OUTCOMES_SYSTEM, build_propose_outcomes_prompt
from .schemas import ProposedOutcomes

BLOOM = ["remember", "understand", "apply", "analyze", "evaluate", "create"]
PACK_BUDGET_CHARS = 6000
PACK_DOC_CHARS = 2500
BLOOM_TOLERANCE_PP = 15  # percentage points a level may deviate from its target before it is called out


def norm_bloom(b: str) -> str:
    b = (b or "").strip().lower()
    return {"analyse": "analyze", "analysis": "analyze", "application": "apply", "knowledge": "remember", "recall": "remember", "synthesis": "create"}.get(b, b) if b else ""


def coverage_report(outcomes: list[dict], items: list[dict], bloom_targets: dict[str, float], min_items: int) -> dict:
    """outcomes: [{id, code, text, bloom, status}], items: approved bank items [{outcome_id, bloom}]. Pure so it is easy to test."""
    approved = [o for o in outcomes if o["status"] == "approved"]
    per = Counter(i["outcome_id"] for i in items if i.get("outcome_id"))
    rows = [{"id": o["id"], "code": o["code"], "text": o["text"], "bloom": o["bloom"], "items": per.get(o["id"], 0), "ok": per.get(o["id"], 0) >= min_items} for o in approved]
    untagged = sum(1 for i in items if not i.get("outcome_id"))
    blooms = Counter(norm_bloom(i.get("bloom")) for i in items if norm_bloom(i.get("bloom")) in BLOOM)
    tagged_total = sum(blooms.values())
    actual = {b: round(100 * blooms.get(b, 0) / tagged_total, 1) if tagged_total else 0.0 for b in BLOOM}
    targets = {norm_bloom(k): float(v) for k, v in (bloom_targets or {}).items() if norm_bloom(k) in BLOOM and v not in (None, "")}
    bloom_rows = [{"level": b, "target": targets.get(b), "actual": actual[b], "items": blooms.get(b, 0),
                   "off": targets.get(b) is not None and tagged_total > 0 and abs(actual[b] - targets[b]) > BLOOM_TOLERANCE_PP} for b in BLOOM]
    gaps = [f"{r['code']} has {r['items']} approved item(s); needs at least {min_items}" for r in rows if not r["ok"]]
    if untagged:
        gaps.append(f"{untagged} approved item(s) are not tagged to an outcome")
    gaps += [f"Bloom '{b['level']}': {b['actual']}% of items vs target {b['target']}%" for b in bloom_rows if b["off"]]
    if targets and abs(sum(targets.values()) - 100) > 1:
        gaps.append(f"Bloom targets add up to {round(sum(targets.values()))}%, not 100%")
    return {"outcomes": rows, "bloom": bloom_rows, "untagged": untagged, "gaps": gaps, "approved_items": len(items), "complete": not gaps and bool(rows)}


def subject_coverage(session: Session, subject_id: int) -> dict:
    from ..models import Blueprint
    outs = [{"id": o.id, "code": o.code, "text": o.text, "bloom": o.bloom, "status": o.status} for o in
            session.exec(select(LearningOutcome).where(LearningOutcome.subject_id == subject_id).order_by(LearningOutcome.id)).all()]
    items = [{"outcome_id": i.outcome_id, "bloom": i.bloom} for i in session.exec(select(BankItem).where(BankItem.subject_id == subject_id, BankItem.status == "approved")).all()]
    bp = session.get(Blueprint, subject_id)
    return coverage_report(outs, items, (bp.bloom_targets if bp else {}) or {}, bp.min_items_per_outcome if bp else 3)


def next_code(existing: list[str]) -> str:
    nums = [int(m.group(1)) for c in existing for m in [re.match(r"LO(\d+)$", c)] if m]
    return f"LO{(max(nums) + 1) if nums else 1}"


def outcomes_for_generation(session: Session, subject_id: int) -> list[dict]:
    return [{"code": o.code, "bloom": o.bloom, "text": o.text} for o in
            session.exec(select(LearningOutcome).where(LearningOutcome.subject_id == subject_id, LearningOutcome.status == "approved").order_by(LearningOutcome.id)).all()]


def resolve_outcome_id(session: Session, subject_id: int, code: str) -> int | None:
    if not code:
        return None
    o = session.exec(select(LearningOutcome).where(LearningOutcome.subject_id == subject_id, LearningOutcome.code == code.strip().upper())).first()
    return o.id if o else None


# ---------------- course pack ----------------
def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", (s or "").lower())}


def select_pack_excerpts(docs: list[dict], topic_titles: list[str], budget: int = PACK_BUDGET_CHARS, per_doc: int = PACK_DOC_CHARS) -> list[dict]:
    """Pick the course-pack documents most relevant to the topics being tested, within a character budget. Pure."""
    want = _tokens(" ".join(topic_titles))
    scored = []
    for d in docs:
        hay = _tokens(d["title"] + " " + d["text"][:4000])
        scored.append((len(want & hay) if want else 0, d))
    scored.sort(key=lambda x: (-x[0], x[1]["title"]))
    out, used = [], 0
    for score, d in scored:
        if want and score == 0 and out:
            continue  # unrelated once we already have something relevant
        text = d["text"][:per_doc]
        if used + len(text) > budget and out:
            break
        out.append({"title": d["title"], "kind": d["kind"], "text": text[: max(0, budget - used)] if not out else text})
        used += len(text)
    return out


def pack_for_generation(session: Session, subject_id: int, topic_titles: list[str]) -> list[dict]:
    docs = [{"title": d.title, "kind": d.kind, "text": d.text} for d in session.exec(select(CoursePackDoc).where(CoursePackDoc.subject_id == subject_id)).all() if d.text.strip()]
    return select_pack_excerpts(docs, topic_titles) if docs else []


# ---------------- AI: propose outcomes ----------------
async def propose_outcomes(session: Session, subject_id: int) -> list[LearningOutcome]:
    subj = session.get(Subject, subject_id)
    topics = list(session.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == subject_id).order_by(SyllabusTopic.unit_no)).all())
    tdicts = [{"unit_no": t.unit_no, "title": t.title, "content": t.content or t.outcomes} for t in topics]
    out, _ = await ask_json(task="propose_outcomes", system=PROPOSE_OUTCOMES_SYSTEM, prompt=build_propose_outcomes_prompt(subject=subj.name, topics=tdicts, syllabus_text=subj.syllabus_text),
                            schema=ProposedOutcomes, purpose="generate", max_tokens=3000, meta={"topics": [t["title"] for t in tdicts]})
    existing = [o.code for o in session.exec(select(LearningOutcome).where(LearningOutcome.subject_id == subject_id)).all()]
    created = []
    for p in out.outcomes[:10]:
        if not p.text.strip():
            continue
        topic = next((t for t in topics if t.title.lower() == p.topic.strip().lower()), None)
        code = next_code(existing)
        existing.append(code)
        o = LearningOutcome(subject_id=subject_id, code=code, text=p.text.strip()[:400], bloom=norm_bloom(p.bloom) if norm_bloom(p.bloom) in BLOOM else "apply", topic_id=topic.id if topic else None)
        session.add(o)
        created.append(o)
    session.commit()
    return created
