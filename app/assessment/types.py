"""Catalogue of assessment types. Adding a type = adding an entry here."""
from dataclasses import dataclass

# response formats understood by the UI and grader
SINGLE_CHOICE = "single_choice"
CHOICE_CONFIDENCE = "choice_confidence"
CHOICE_REASON = "choice_reason"
TEXT = "text"
NUMERIC = "numeric"
RANKING = "ranking"

AUTO_FORMATS = {SINGLE_CHOICE, CHOICE_CONFIDENCE}


@dataclass(frozen=True)
class AssessmentType:
    key: str
    name: str
    category: str  # conventional | unconventional | planned
    description: str
    fmt: str
    guidance: str  # instructions for the question writer
    grading_guidance: str = ""  # extra instructions for the grader
    default_count: int = 5
    default_marks: float = 10
    word_limit: int | None = None
    available: bool = True

    @property
    def auto(self) -> bool:
        return self.fmt in AUTO_FORMATS

    def public(self) -> dict:
        return {
            "key": self.key, "name": self.name, "category": self.category,
            "description": self.description, "fmt": self.fmt, "default_count": self.default_count,
            "auto_graded": self.auto, "available": self.available,
        }


_T = [
    AssessmentType(
        "mcq", "Multiple choice", "conventional",
        "Classic single-answer questions with instant, objective scoring.",
        SINGLE_CHOICE,
        "Write single-best-answer MCQs with exactly 4 options (ids A-D). Distractors must be plausible and reflect real errors. "
        "Fill option_feedback with a one-line reason each wrong option is wrong. 1 mark each unless told otherwise.",
        default_count=10, default_marks=1,
    ),
    AssessmentType(
        "short_answer", "Short answer", "conventional",
        "Concise written answers (3-6 sentences) testing precise understanding.",
        TEXT,
        "Write questions answerable in 3-6 sentences. answer_key must list the key points a full-mark answer contains. "
        "Rubric criteria = accuracy of key points, use of correct terminology/framework, clarity.",
        default_count=6, default_marks=5, word_limit=150,
    ),
    AssessmentType(
        "essay", "Essay / long answer", "conventional",
        "Extended argued answers assessed on depth, structure and evidence.",
        TEXT,
        "Write open, discussion-type questions that need an argued answer of 400-600 words. answer_key = outline of strong arguments and "
        "examples. Rubric: depth of analysis, use of concepts/frameworks, evidence & examples, structure & clarity, critical evaluation.",
        default_count=2, default_marks=20, word_limit=700,
    ),
    AssessmentType(
        "numerical", "Numerical / quantitative problem", "conventional",
        "Calculation problems; final value is checked automatically, method is marked by AI.",
        NUMERIC,
        "Write quantitative problems as TEMPLATES so every student gets different numbers. Put {placeholders} in prompt/exhibit for every number the student "
        "needs, define each in params as {name:{min,max,step,decimals}} (ranges must give realistic, clean numbers), optional derived:[{name,expr}] intermediate values, "
        "and formula = an arithmetic expression (operators + - * / ** %, functions sqrt, log, exp, abs, min, max, round) over params/derived that yields the final numeric "
        "answer. Never divide by something that can be zero. Write answer_key as the worked method using the same {placeholders} and {result} for the final value "
        "(the code fills them in). Set tolerance_pct (e.g. 1) and unit; do NOT set correct_value for templates. "
        "Rubric: correct method/formula (most marks), correct intermediate steps, correct final value, interpretation.",
        "The system tells you whether the student's final value matches the key within tolerance. Award method marks even when the final value is wrong, "
        "but identify exactly where the working went wrong.",
        default_count=4, default_marks=10,
    ),
    AssessmentType(
        "case_study", "Case study (multi-part)", "conventional",
        "A realistic business scenario followed by analytical questions.",
        TEXT,
        "Each question is a self-contained mini-case (150-250 words in exhibit, realistic Indian/global company context, numbers where useful) "
        "plus a prompt with 2-3 labelled parts (a), (b), (c). answer_key = expected analysis per part. "
        "Rubric: diagnosis of the real issue, application of course frameworks, quality of recommendation, justification with case facts.",
        default_count=2, default_marks=20, word_limit=600,
    ),
    AssessmentType(
        "calibrated_mcq", "Confidence-calibrated MCQ", "unconventional",
        "MCQs where you also state how sure you are. Rewards being right AND knowing what you know; shows your over/under-confidence profile.",
        CHOICE_CONFIDENCE,
        "Write single-best-answer MCQs with exactly 4 options (ids A-D) of varied difficulty so students can't be uniformly sure. "
        "Include some questions with a tempting-but-wrong option. option_feedback per wrong option. 1 mark each.",
        default_count=10, default_marks=1,
    ),
    AssessmentType(
        "misconception_probe", "Misconception probe", "unconventional",
        "Pick the answer, then explain why in one or two sentences. Wrong options are the field's classic misconceptions, so feedback tells you WHICH misconception you hold.",
        CHOICE_REASON,
        "Write MCQs (4 options, ids A-D) where each wrong option embodies a specific, common misconception from this subject. "
        "option_feedback[x] must NAME the misconception behind option x. Marks: 40% for the correct choice, 60% for the reasoning. "
        "Rubric: correct choice (40%), reasoning shows true understanding of the concept (40%), reasoning free of the misconception (20%).",
        "Grade the reasoning, not the choice alone: a correct choice with a lucky/incorrect justification must lose reasoning marks; "
        "a wrong choice with a partially right justification earns partial marks. Name the misconception you detect.",
        default_count=5, default_marks=5,
    ),
    AssessmentType(
        "spot_the_flaw", "Spot the flaw", "unconventional",
        "A plausible memo, analysis or strategy with planted errors. Find them, say why they matter, and fix them.",
        TEXT,
        "In exhibit, write a convincing 150-300 word business memo / financial analysis / strategy note on the topic containing 3-5 planted flaws "
        "(wrong logic, misapplied framework, faulty number, unsupported assumption, survivorship bias, etc.). The prompt asks the student to identify "
        "each flaw, explain why it is wrong and propose the fix. answer_key = numbered list of planted flaws with the correct reasoning. "
        "Rubric: one criterion per flaw (detection + explanation + fix), plus one for not flagging correct statements as errors.",
        "Credit flaws the student found even if worded differently. Penalise 'false positives' (calling correct statements wrong) under the last criterion.",
        default_count=2, default_marks=10,
    ),
    AssessmentType(
        "assumption_audit", "Assumption audit", "unconventional",
        "Given a recommendation, surface the hidden assumptions and say how you would test each.",
        TEXT,
        "In exhibit, give a confident recommendation/business plan (100-200 words, with figures). The prompt asks the student to list the 4-6 most important "
        "hidden assumptions that must hold, rank them by risk, and say how each could be tested cheaply. answer_key = the key assumptions an expert would find. "
        "Rubric: coverage of critical assumptions, quality of ranking, practicality of tests, insight beyond the obvious.",
        default_count=2, default_marks=10,
    ),
    AssessmentType(
        "exec_brief", "Explain it to the CEO", "unconventional",
        "A hard word cap and a non-expert decision-maker: can you distil the idea and tell them what to do?",
        TEXT,
        "Write prompts that give a situation and ask for a brief (max 120 words) to a CEO/board member with no background in the subject, "
        "ending with a clear recommendation. Set word_limit to 120. answer_key = what a strong brief includes. "
        "Rubric: accuracy, clarity without jargon, prioritisation of what matters, actionable recommendation, brevity discipline.",
        "Penalise jargon, hedging, and exceeding the word limit. Reward a decisive, accurate, plain-language answer.",
        default_count=3, default_marks=10, word_limit=120,
    ),
    AssessmentType(
        "decision_memo", "Decision under uncertainty + pre-mortem", "unconventional",
        "Make a call with incomplete information, justify the trade-offs, then explain how your decision could fail.",
        TEXT,
        "Exhibit: a decision scenario with 2-3 options, incomplete/conflicting data and a deadline. The prompt asks for (a) the decision, (b) the key trade-offs "
        "and what evidence drove it, (c) a pre-mortem: assume the decision failed in 12 months - the three most likely causes and early-warning signals. "
        "Do NOT make one option obviously right. answer_key = the strongest lines of reasoning and the key risks. "
        "Rubric: decision clarity, use of evidence and frameworks, trade-off reasoning, quality of pre-mortem, awareness of uncertainty.",
        default_count=2, default_marks=15,
    ),
    AssessmentType(
        "grade_the_answer", "Grade this answer", "unconventional",
        "Be the examiner: mark a sample answer against a rubric and justify your marks. Shows whether you can tell good reasoning from bad.",
        TEXT,
        "Exhibit: (1) the question, (2) a sample student answer of 100-200 words with a mix of strengths and specific weaknesses, (3) a 3-4 criterion marking rubric "
        "with marks. The prompt tells the student to start with 'Score: x/N' then justify the marks per criterion, and say what the answer should have contained. "
        "answer_key = the expert's score per criterion with reasons and the missing content.",
        "Compare the student's marking with the expert evaluation in the key. Reward accurate scores AND correct justification; "
        "a score near the expert's but with wrong reasons earns little. Check that they identified the answer's real weaknesses.",
        default_count=2, default_marks=10,
    ),
    AssessmentType(
        "data_interpretation", "Exhibit interpretation", "unconventional",
        "Read tables and ratios and say what they mean for the business - insight over arithmetic.",
        TEXT,
        "Exhibit: a markdown table or two (financial ratios, market share trends, KPI dashboard) for a realistic company, with subtle patterns. "
        "The prompt asks what the data says, what is surprising or concerning, what additional data is needed, and what action to take. "
        "answer_key = the key insights and implications. Rubric: correct reading of data, identification of the non-obvious pattern, implications, next steps.",
        default_count=2, default_marks=10,
    ),
    AssessmentType(
        "ranking_justify", "Rank and justify", "unconventional",
        "Prioritise a set of options (risks, projects, strategies) and defend your order.",
        RANKING,
        "Provide 4-6 items (ids i1, i2, ...) in a realistic prioritisation scenario in the prompt/exhibit, and fill correct_order with the expert order "
        "(most to least important) - there should be a defensible expert order but genuine tension. The student orders them and justifies in 3-5 sentences. "
        "answer_key = expert reasoning for the order. Rubric: ordering reasonableness vs expert, reasoning quality, trade-off awareness, criteria stated explicitly.",
        "A different order can earn high marks if the reasoning is strong and criteria are explicit; compare to the expert order but don't require identity.",
        default_count=3, default_marks=10,
    ),
    AssessmentType(
        "fermi_estimation", "Fermi / market-sizing", "unconventional",
        "Estimate something you can't look up. Marks go to structure, assumptions and sanity checks, not the exact number.",
        TEXT,
        "Pose an estimation question relevant to the subject (market size, capacity, break-even volume, cost). The student must decompose the problem, "
        "state assumptions with numbers, compute, sanity-check, and say what would change the estimate most. answer_key = one reasonable decomposition with an "
        "order-of-magnitude result (state plausible range). Rubric: decomposition logic, explicit & reasonable assumptions, arithmetic consistency, sanity check, sensitivity.",
        "Do not penalise for a different final number if within a defensible range; mark the method.",
        default_count=2, default_marks=10,
    ),
    AssessmentType(
        "ethical_dilemma", "Ethical dilemma", "unconventional",
        "A stakeholder conflict with no clean answer: apply ethical and governance frameworks and commit to a course of action.",
        TEXT,
        "Exhibit: a realistic managerial dilemma (150-250 words) with at least 3 stakeholders and competing legitimate interests, tied to the subject. "
        "Prompt: identify the ethical issues, analyse using at least one framework, recommend an action and a communication plan. "
        "answer_key = issues, relevant frameworks and a defensible range of recommendations. "
        "Rubric: issue identification, framework application, stakeholder analysis, recommendation quality, practicality.",
        "Don't mark the 'side' chosen; mark the quality of reasoning and stakeholder awareness.",
        default_count=1, default_marks=15,
    ),
    AssessmentType(
        "teach_back", "Teach it back", "unconventional",
        "Explain a concept to a new colleague with an analogy and an example. You can't fake this if you don't truly understand it.",
        TEXT,
        "Pick a core concept from the syllabus and ask the student to explain it to a smart colleague from a different function (max 200 words), including one "
        "analogy, one concrete business example, and one common mistake to avoid. answer_key = the essential ideas and example ideas. "
        "Rubric: conceptual accuracy, clarity of explanation, quality of analogy, relevance of example, awareness of pitfalls.",
        "Penalise analogies that mislead or examples that don't actually illustrate the concept.",
        default_count=3, default_marks=10, word_limit=200,
    ),
    # --- planned (multi-turn) ---
    AssessmentType("socratic_viva", "Adaptive viva (coming soon)", "planned",
                   "AI follows up on the weakest part of each answer until understanding is established.", TEXT, "", available=False),
    AssessmentType("negotiation_roleplay", "Stakeholder role-play (coming soon)", "planned",
                   "Multi-turn negotiation with an AI counter-party.", TEXT, "", available=False),
    AssessmentType("mixed_adaptive", "Adaptive mix (coming soon)", "planned",
                   "Blends types and adapts difficulty as you go.", TEXT, "", available=False),
]

TYPES: dict[str, AssessmentType] = {t.key: t for t in _T}


def get_type(key: str) -> AssessmentType:
    if key not in TYPES or not TYPES[key].available:
        raise KeyError(key)
    return TYPES[key]
