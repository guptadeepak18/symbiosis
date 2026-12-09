"""Faculty question bank: AI drafts (verified) -> faculty edit/approve -> drawn into students' tests per the subject's bank ratio."""
from __future__ import annotations

import logging

from sqlmodel import Session, select

from ..ai.base import AIError
from ..db import get_engine
from ..models import BankJob, LearningOutcome, Subject, SyllabusTopic
from .blueprint import norm_bloom, outcomes_for_generation, pack_for_generation, resolve_outcome_id
from .generator import generate_questions
from .safe_eval import instantiate
from .types import get_type
from .verify import verify_questions
from ..models import BankItem

log = logging.getLogger("symbiosis.bank")


async def run_bank_job(job_id: int, difficulty: str, topic_ids: list[int], outcome_id: int | None = None) -> None:
    engine = get_engine()
    try:
        with Session(engine) as db:
            job = db.get(BankJob, job_id)
            subj = db.get(Subject, job.subject_id)
            atype = get_type(job.type_key)
            topics = list(db.exec(select(SyllabusTopic).where(SyllabusTopic.subject_id == subj.id).order_by(SyllabusTopic.unit_no)).all())
            topics = [t for t in topics if t.id in topic_ids] if topic_ids else topics
            tdicts = [{"unit_no": t.unit_no, "title": t.title, "content": t.content or t.outcomes} for t in topics]
            existing = [i.payload.get("prompt", "") for i in db.exec(select(BankItem).where(BankItem.subject_id == subj.id, BankItem.type_key == atype.key).limit(40)).all()]
            kwargs = dict(atype=atype, subject_name=subj.name, syllabus_text=subj.syllabus_text, faculty_guidance=subj.faculty_guidance, programme="MBA/PGDM", year=None,
                          topics=tdicts, difficulty=difficulty, count=job.requested, recent_prompts=existing[-15:],
                          outcomes=outcomes_for_generation(db, subj.id) or None, pack=pack_for_generation(db, subj.id, [t["title"] for t in tdicts]) or None)
            target = db.get(LearningOutcome, outcome_id) if outcome_id else None
            if target:
                kwargs["note"] = f"Every question in this batch must assess outcome {target.code} ({target.text}) at Bloom level '{target.bloom}'. Set outcome='{target.code}' and bloom='{target.bloom}'."
            sname, titles = subj.name, [t["title"] for t in tdicts]
        qs = await generate_questions(**kwargs)
        sample = [instantiate(q, f"bank:{job_id}:{i}") for i, q in enumerate(qs)]
        ver = await verify_questions(qs=sample, fmt=atype.fmt, subject_name=sname, topic_titles=titles)
        with Session(engine) as db:
            job = db.get(BankJob, job_id)
            for q, v in zip(qs, ver):
                oid = outcome_id or resolve_outcome_id(db, job.subject_id, q.outcome)
                lo = db.get(LearningOutcome, oid) if oid else None
                db.add(BankItem(subject_id=job.subject_id, type_key=job.type_key, difficulty=difficulty, topic=q.topic, status="draft", source="ai",
                                payload=q.model_dump(), verification=v, created_by=job.created_by, outcome_id=oid, bloom=(lo.bloom if (outcome_id and lo) else (norm_bloom(q.bloom) or (lo.bloom if lo else "")))))
            job.created, job.status = len(qs), "done"
            job.message = f"{sum(1 for v in ver if v['ok'] is False)} flagged by the verifier" if any(v["ok"] is False for v in ver) else ""
            db.add(job)
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("bank job %s failed", job_id)
        with Session(engine) as db:
            job = db.get(BankJob, job_id)
            if job:
                job.status, job.message = "failed", (str(e) if isinstance(e, AIError) else f"Failed: {e}")[:300]
                db.add(job)
                db.commit()
