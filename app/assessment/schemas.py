"""Pydantic shapes for what the AI must return."""
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Option(BaseModel):
    id: str
    text: str


class RubricItem(BaseModel):
    criterion: str
    max_marks: float = Field(gt=0)
    descriptor: str = ""


class ParamSpec(BaseModel):
    min: float
    max: float
    step: float = 1
    decimals: int = 0


class Derived(BaseModel):
    name: str
    expr: str


class GenQuestion(BaseModel):
    prompt: str
    exhibit: str = ""  # case text, table, flawed memo, sample answer... (markdown)
    topic: str = ""
    marks: float = Field(gt=0)
    options: list[Option] = []
    items: list[Option] = []  # ranking items
    word_limit: int | None = None
    correct_option: str = ""
    correct_order: list[str] = []
    correct_value: float | None = None
    tolerance_pct: float = 1.0
    unit: str = ""
    # templated numerical questions: {name} placeholders in prompt/exhibit/answer_key, numbers drawn per student, key computed by code
    params: dict[str, ParamSpec] = {}
    derived: list[Derived] = []
    formula: str = ""  # expression over params/derived giving the final numeric answer
    answer_key: str = ""  # model answer / key points / planted flaws / expert evaluation
    rubric: list[RubricItem] = []
    explanation: str = ""
    option_feedback: dict[str, str] = {}
    outcome: str = ""  # learning-outcome code this question assesses (blueprint)
    bloom: str = ""
    pack_refs: list[str] = []  # titles of course-pack documents the question is built on


class GenAssessment(BaseModel):
    title: str
    instructions: str = ""
    questions: list[GenQuestion]


class CriterionGrade(BaseModel):
    criterion: str
    score: float
    max: float = 0
    evidence: str = ""
    comment: str = ""


class GradeOut(BaseModel):
    criteria: list[CriterionGrade] = []
    strengths: list[str] = []
    mistakes: list[str] = []
    critical_feedback: str = ""
    how_to_improve: str = ""
    confidence: float = 0.8
    adjudication_note: str = ""


class SummaryOut(BaseModel):
    overall_comment: str = ""
    priorities: list[str] = []
    patterns: list[str] = []


class ParsedTopic(BaseModel):
    unit_no: int = 1
    title: str
    content: str = ""
    outcomes: str = ""


class ParsedSyllabus(BaseModel):
    topics: list[ParsedTopic]


# ---- verification ----
class Solution(BaseModel):
    q: int
    answer: str = ""
    answerable: bool = True
    ambiguity: str = ""


class SolverOut(BaseModel):
    solutions: list[Solution]


class Verdict(BaseModel):
    q: int
    ok: bool = True
    severity: str = "none"  # none | minor | major
    issues: list[str] = []


class CriticOut(BaseModel):
    verdicts: list[Verdict]


# ---- defence (follow-up) ----
class DefenceQ(BaseModel):
    q: int  # which original question (1-based position) this probes
    prompt: str
    looks_for: str = ""  # what a student who truly understands would say
    rubric: list[RubricItem] = []


class DefenceOut(BaseModel):
    items: list[DefenceQ]


class UptakeGen(BaseModel):
    prompt: str
    exhibit: str = ""
    key_points: list[str]
    looks_for: str = ""

    @model_validator(mode="after")
    def _need_points(self):
        if len(self.key_points) < 2 or not self.prompt.strip():
            raise ValueError("need a prompt and at least 2 key_points")
        return self


class UptakePointGrade(BaseModel):
    point: str = ""
    level: Literal["full", "partial", "none"]
    evidence: str = ""


class UptakeGradeOut(BaseModel):
    points: list[UptakePointGrade]
    critical_feedback: str = ""
    how_to_improve: str = ""


class DigestTheme(BaseModel):
    theme: str
    explanation: str = ""
    topic: str = ""
    evidence_ids: list[int] = []
    reteach: str = ""


class DigestOut(BaseModel):
    themes: list[DigestTheme] = []


class ProposedOutcome(BaseModel):
    text: str
    bloom: str = "apply"
    topic: str = ""


class ProposedOutcomes(BaseModel):
    outcomes: list[ProposedOutcome]
