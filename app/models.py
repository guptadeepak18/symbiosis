from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(index=True, unique=True)
    name: str
    role: str = "student"  # student | faculty | admin
    password_hash: str
    programme: Optional[str] = None  # MBA | PGDM
    year: Optional[int] = None  # 1 | 2
    active: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class Subject(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    name: str
    programme: Optional[str] = None  # None = both
    year: Optional[int] = None  # None = both years
    description: str = ""
    syllabus_text: str = ""
    faculty_guidance: str = ""
    disabled_types: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    active: bool = True


class SyllabusTopic(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    unit_no: int = 1
    title: str
    content: str = ""
    outcomes: str = ""


class FacultyAssignment(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("faculty_id", "subject_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    faculty_id: int = Field(foreign_key="user.id", index=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)


class Assessment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    student_id: int = Field(foreign_key="user.id", index=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    type_key: str
    difficulty: str = "medium"
    topic_ids: list[int] = Field(default_factory=list, sa_column=Column(JSON))
    num_questions: int = 5
    time_limit_min: Optional[int] = None
    status: str = "generating"  # generating|ready|submitted|grading|graded|failed
    title: str = ""
    instructions: str = ""
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    started_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    total: Optional[float] = None
    max_total: Optional[float] = None
    band: str = ""
    report: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # --- scheduled / verified tests ---
    schedule_id: Optional[int] = Field(default=None, foreign_key="testschedule.id", index=True)
    mode: str = "practice"  # practice | verified
    settings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # effective per-student settings
    defence_required: bool = False
    defence_expires_at: Optional[datetime] = None
    composition: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # bank vs AI mix, verification summary
    # --- learning loop (Phase B) ---
    predicted_percent: Optional[float] = None  # student's own forecast, entered before submitting


class Question(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    assessment_id: int = Field(foreign_key="assessment.id", index=True)
    position: int
    fmt: str  # response format
    prompt: str
    marks: float
    topic: str = ""
    # shown to student
    public: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # hidden until graded: answer key, rubric, flaws, explanation...
    secret: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    reported: bool = False
    source: str = "ai"  # ai | bank
    bank_item_id: Optional[int] = Field(default=None, foreign_key="bankitem.id")
    verified: Optional[bool] = None
    verification: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class Answer(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("question_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    question_id: int = Field(foreign_key="question.id", index=True)
    content: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    telemetry: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # typing/paste metrics (flag-only)
    updated_at: datetime = Field(default_factory=utcnow)


class Grade(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("question_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    question_id: int = Field(foreign_key="question.id", index=True)
    score: float = 0
    max_score: float = 0
    detail: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    confidence: float = 1.0
    auto: bool = False
    flagged: bool = False
    provider: str = ""
    model: str = ""
    prompt_version: str = ""
    raw_response: str = ""
    override_score: Optional[float] = None
    override_comment: str = ""
    override_by: Optional[int] = Field(default=None, foreign_key="user.id")
    graded_at: datetime = Field(default_factory=utcnow)


class QuestionReport(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    question_id: int = Field(foreign_key="question.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    reason: str
    created_at: datetime = Field(default_factory=utcnow)


class AIUsage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    task: str
    provider: str
    model: str = ""
    ok: bool = True
    seconds: float = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0
    created_at: datetime = Field(default_factory=utcnow)


class SubjectTypePolicy(SQLModel, table=True):
    """How much of a subject's tests of one type come from the approved question bank (rest is AI-generated)."""
    __table_args__ = (UniqueConstraint("subject_id", "type_key"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    type_key: str
    faculty_bank_pct: int = 0
    admin_bank_pct: Optional[int] = None  # admin override; wins when set
    gate_required: bool = False  # admin: Verified use of this AI-graded type needs a passing, current gold-set run


class StudentGroup(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    name: str
    created_by: Optional[int] = Field(default=None, foreign_key="user.id")


class GroupMember(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("group_id", "student_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    group_id: int = Field(foreign_key="studentgroup.id", index=True)
    student_id: int = Field(foreign_key="user.id", index=True)


class TestSchedule(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    created_by: int = Field(foreign_key="user.id")
    title: str
    instructions: str = ""
    status: str = "draft"  # draft | published | cancelled
    opens_at: datetime
    closes_at: datetime  # last moment a student may START
    duration_min: int = 30
    total_marks: float = 20
    difficulty: str = "medium"
    num_questions: Optional[int] = None  # None = the type's default
    allowed_types: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    topic_ids: list[int] = Field(default_factory=list, sa_column=Column(JSON))
    defence_weight_pct: int = 20
    defence_items: int = 2
    defence_seconds: int = 90
    audience_group_ids: list[int] = Field(default_factory=list, sa_column=Column(JSON))  # empty = everyone eligible
    overrides: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))  # per-group customisation
    created_at: datetime = Field(default_factory=utcnow)
    supervised: bool = False  # invigilated anchor session: students need the room's access code to start
    access_code: str = ""


class BankItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    type_key: str = Field(index=True)
    difficulty: str = "medium"
    topic: str = ""
    status: str = "draft"  # draft | approved | retired
    source: str = "ai"  # ai | manual
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # GenQuestion (templates allowed)
    verification: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_by: Optional[int] = Field(default=None, foreign_key="user.id")
    approved_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)
    times_used: int = 0
    score_sum: float = 0  # sum of fractions scored, for item analysis
    reports: int = 0
    outcome_id: Optional[int] = Field(default=None, foreign_key="learningoutcome.id", index=True)
    bloom: str = ""
    flags: list[Any] = Field(default_factory=list, sa_column=Column(JSON))  # item-analysis findings


class BankJob(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    type_key: str
    requested: int = 0
    created: int = 0
    status: str = "running"  # running | done | failed
    message: str = ""
    created_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)


class DefenceItem(SQLModel, table=True):
    """A follow-up question aimed at the student's own written answer."""
    id: Optional[int] = Field(default=None, primary_key=True)
    assessment_id: int = Field(foreign_key="assessment.id", index=True)
    question_id: int = Field(foreign_key="question.id")
    position: int
    prompt: str
    marks: float
    seconds: int = 90
    secret: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # what understanding looks like + rubric
    status: str = "pending"  # pending | answered | timeout
    answer: str = ""
    presented_at: Optional[datetime] = None
    answered_at: Optional[datetime] = None
    score: Optional[float] = None
    detail: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    confidence: float = 1.0
    graded: bool = False


class AttemptEvent(SQLModel, table=True):
    """Client-side integrity events (flag-only signals for faculty, never an automatic penalty)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    assessment_id: int = Field(foreign_key="assessment.id", index=True)
    question_id: Optional[int] = None
    kind: str  # paste_blocked | copy_blocked | contextmenu_blocked | key_blocked | blur | focus | hidden | visible
    value: int = 0  # e.g. ms hidden
    at: datetime = Field(default_factory=utcnow)


class UptakeLoop(SQLModel, table=True):
    """Feedback-uptake step: after a result, the student states what they'll change and re-tries a fresh question on their weakest point."""
    __table_args__ = (UniqueConstraint("assessment_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    assessment_id: int = Field(foreign_key="assessment.id", index=True)
    student_id: int = Field(foreign_key="user.id", index=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    status: str = "preparing"  # preparing | ready | plan_saved | graded | not_needed | failed
    target_question_id: Optional[int] = Field(default=None, foreign_key="question.id")
    topic: str = ""
    weakness: str = ""
    original_percent: Optional[float] = None
    retry: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))        # public: prompt, exhibit, marks, word_limit
    retry_secret: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # key points (hidden until graded)
    plan_text: str = ""
    plan_at: Optional[datetime] = None
    retry_answer: str = ""
    retry_percent: Optional[float] = None
    retry_detail: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    completed_at: Optional[datetime] = None


class MisconceptionDigest(SQLModel, table=True):
    """Cached AI clustering of the batch's recorded mistakes into misconception themes (counts are computed in code)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    schedule_id: Optional[int] = Field(default=None, foreign_key="testschedule.id", index=True)
    input_hash: str = ""
    themes: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    n_students: int = 0
    n_evidence: int = 0
    created_at: datetime = Field(default_factory=utcnow)


# ---------------- Phase C: rigour & operations ----------------
class LearningOutcome(SQLModel, table=True):
    """Blueprint row: a faculty-approved learning outcome with a Bloom level. Questions are tagged to outcomes and coverage is checked in code."""
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    code: str  # LO1, LO2...
    text: str
    bloom: str = "apply"  # remember|understand|apply|analyze|evaluate|create
    topic_id: Optional[int] = Field(default=None, foreign_key="syllabustopic.id")
    status: str = "draft"  # draft | approved
    created_at: datetime = Field(default_factory=utcnow)


class Blueprint(SQLModel, table=True):
    subject_id: int = Field(foreign_key="subject.id", primary_key=True)
    bloom_targets: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # {"apply": 40, ...} percent of approved items
    min_items_per_outcome: int = 3


class CoursePackDoc(SQLModel, table=True):
    """Course-specific material (class cases, lecture frameworks, local data) that questions are grounded in and cite."""
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    title: str
    kind: str = "other"  # case | lecture | data | other
    text: str = ""
    created_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)


class GoldItem(SQLModel, table=True):
    """A faculty hand-marked answer used to measure how well the AI grader agrees with humans."""
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    type_key: str = Field(index=True)
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # prompt, exhibit, answer_key, rubric, marks, fmt
    answer_text: str = ""
    faculty_score: float = 0
    source_question_id: Optional[int] = Field(default=None, foreign_key="question.id")  # only to avoid re-sampling; the student is not recorded
    created_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)


class GoldRun(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    type_key: str = Field(index=True)
    prompt_version: str = ""
    model: str = ""
    dual: bool = False
    n: int = 0
    qwk: Optional[float] = None
    mae_pct: Optional[float] = None
    bias_pct: Optional[float] = None
    passed: bool = False
    status: str = "done"  # running | done | failed
    reason: str = ""
    details: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    started_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)


class OralCheck(SQLModel, table=True):
    """Faculty live-viva queue: flagged attempts plus a random sample. The viva outcome can override the total."""
    __table_args__ = (UniqueConstraint("assessment_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    assessment_id: int = Field(foreign_key="assessment.id", index=True)
    student_id: int = Field(foreign_key="user.id", index=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    reasons: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    status: str = "pending"  # pending | done
    outcome: str = ""  # confirmed | adjusted | concern
    notes: str = ""
    old_total: Optional[float] = None
    new_total: Optional[float] = None
    done_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)
    done_at: Optional[datetime] = None


class Appeal(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    assessment_id: int = Field(foreign_key="assessment.id", index=True)
    question_id: Optional[int] = Field(default=None, foreign_key="question.id")
    student_id: int = Field(foreign_key="user.id", index=True)
    subject_id: int = Field(foreign_key="subject.id", index=True)
    reason: str
    status: str = "open"  # open | upheld | partial | rejected
    response: str = ""
    old_score: Optional[float] = None
    new_score: Optional[float] = None
    decided_by: Optional[int] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: Optional[datetime] = None
