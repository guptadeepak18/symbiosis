"""AI question writing. `generate_questions` is pure (no DB) and used both for live tests and for question-bank drafts."""
from __future__ import annotations

import logging
import random

from ..ai.service import ask_json
from .prompts import GEN_SYSTEM, build_generation_prompt
from .safe_eval import is_template, validate_template
from .schemas import GenAssessment, GenQuestion
from .scoring import normalise_rubric
from .types import CHOICE_CONFIDENCE, CHOICE_REASON, NUMERIC, RANKING, SINGLE_CHOICE, AssessmentType
from ..models import Question

log = logging.getLogger("symbiosis.generator")
CHOICE_FORMATS = {SINGLE_CHOICE, CHOICE_CONFIDENCE, CHOICE_REASON}


def validate_generation(fmt: str, count: int):
    def _v(g: GenAssessment):
        if len(g.questions) < max(1, int(count * 0.6)):
            raise ValueError(f"Expected {count} questions but got {len(g.questions)}")
        for i, q in enumerate(g.questions, 1):
            if not q.prompt.strip():
                raise ValueError(f"Question {i} has an empty prompt")
            if fmt in CHOICE_FORMATS:
                ids = [o.id for o in q.options]
                if len(ids) < 3 or len(set(ids)) != len(ids):
                    raise ValueError(f"Question {i} needs 3-5 options with unique ids")
                if q.correct_option not in ids:
                    raise ValueError(f"Question {i}: correct_option '{q.correct_option}' is not one of {ids}")
            if fmt == RANKING:
                ids = [x.id for x in q.items]
                if len(ids) < 3 or sorted(q.correct_order) != sorted(ids):
                    raise ValueError(f"Question {i}: items must be 3+ and correct_order must be a permutation of item ids")
            if fmt == NUMERIC:
                if is_template(q):
                    try:
                        validate_template(q)
                    except ValueError as e:
                        raise ValueError(f"Question {i}: bad numerical template: {e}") from e
                elif q.correct_value is None:
                    raise ValueError(f"Question {i}: numerical question needs a template (params+formula) or correct_value")
            if fmt not in CHOICE_FORMATS - {CHOICE_REASON} and not q.answer_key.strip():
                raise ValueError(f"Question {i}: answer_key is required")
    return _v


def answer_positions(count: int) -> list[str]:
    """Balanced, shuffled target letters for the correct option (LLMs over-use B/C). Given to the model in the prompt,
    so free-text references like 'option C' in the key/rubric stay consistent with the options."""
    letters = [("ABCD")[i % 4] for i in range(count)]
    random.shuffle(letters)
    return letters


async def generate_questions(
    *, atype: AssessmentType, subject_name: str, syllabus_text: str, faculty_guidance: str, programme: str, year: int | None,
    topics: list[dict], difficulty: str, count: int, recent_prompts: list[str], note: str = "",
    outcomes: list[dict] | None = None, pack: list[dict] | None = None,
) -> list[GenQuestion]:
    positions = answer_positions(count) if atype.fmt in CHOICE_FORMATS else []
    prompt = build_generation_prompt(
        atype=atype, subject_name=subject_name, programme=programme, year=year, topics=topics, syllabus_excerpt=syllabus_text,
        difficulty=difficulty, count=count, guidance=faculty_guidance + ("\n" + note if note else ""), recent_prompts=recent_prompts,
        correct_positions=positions, outcomes=outcomes, pack=pack,
    )
    meta = {"type_key": atype.key, "fmt": atype.fmt, "count": count, "marks": atype.default_marks, "word_limit": atype.word_limit,
            "topic_titles": [t["title"] for t in topics]}
    gen, _ = await ask_json(task="generate", system=GEN_SYSTEM, prompt=prompt, schema=GenAssessment, purpose="generate",
                            max_tokens=16000, meta=meta, validate=validate_generation(atype.fmt, count))
    qs = gen.questions[:count]
    for q in qs:
        if atype.word_limit and not q.word_limit:
            q.word_limit = atype.word_limit
    return qs


def question_row(assessment_id: int, position: int, fmt: str, q: GenQuestion, *, source: str = "ai", bank_item_id: int | None = None,
                 verification: dict | None = None) -> Question:
    """Concrete (already instantiated) GenQuestion -> DB row. Rubric is normalised to sum to the question's marks."""
    rubric = [] if fmt in (SINGLE_CHOICE, CHOICE_CONFIDENCE) else [r.model_dump() for r in normalise_rubric(q.rubric, q.marks)]
    v = verification or {}
    return Question(
        assessment_id=assessment_id, position=position, fmt=fmt, prompt=q.prompt.strip(), marks=q.marks, topic=q.topic,
        source=source, bank_item_id=bank_item_id, verified=v.get("ok") if v and not v.get("skipped") else None, verification=v,
        public={"exhibit": q.exhibit, "options": [o.model_dump() for o in q.options], "items": [o.model_dump() for o in q.items],
                "word_limit": q.word_limit, "unit": q.unit, "pack_refs": q.pack_refs[:5]},
        secret={"answer_key": q.answer_key, "rubric": rubric, "explanation": q.explanation, "option_feedback": q.option_feedback,
                "correct_option": q.correct_option, "correct_order": q.correct_order, "correct_value": q.correct_value,
                "tolerance_pct": q.tolerance_pct, "outcome": q.outcome, "bloom": q.bloom},
    )
