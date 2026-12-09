from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- app ---
    database_url: str = "sqlite:///./symbiosis.db"
    secret_key: str = "change-me-in-env"
    cookie_secure: bool = False
    session_hours: int = 12
    admin_email: str = "admin@symbiosis.local"
    admin_password: str = ""
    admin_name: str = "Administrator"

    # --- limits ---
    daily_generation_cap: int = 10
    grading_concurrency: int = 3
    max_questions: int = 15
    max_answer_chars: int = 12000

    # --- AI provider: cli | anthropic | openai | fake ---
    ai_provider: str = "cli"
    ai_fallback_provider: str = ""
    ai_timeout_seconds: int = 240
    model_generate: str = ""
    model_grade: str = ""
    model_fast: str = ""
    model_verify: str = ""       # blind solver / critic of generated questions (default: Opus-class)
    model_adjudicate: str = ""   # settles disagreements between the two graders (default: Opus-class)

    # --- assessment integrity pipeline ---
    enable_verification: bool = True   # blind solve + critic on AI-written questions (verified tests and question bank)
    verify_practice: bool = False      # also verify practice-mode questions (slower, more AI calls)
    enable_dual_grading: bool = True   # two independent marks + adjudication in verified tests
    dual_grading_tolerance: float = 0.15  # disagreement (fraction of marks) that triggers adjudication
    defence_grace_seconds: int = 12
    defence_expiry_minutes: int = 20   # follow-ups must be answered within this long after submitting

    auto_schema: bool = True           # dev convenience: create tables/columns at startup. Set false in production and run `python -m app.migrate`
    # --- rigour & operations (phase C) ---
    gold_min_items: int = 30           # hand-marked answers needed per type before the grader can be cleared
    gold_qwk_min: float = 0.75         # quadratic-weighted kappa between AI and faculty marks
    gold_mae_max_pct: float = 10.0     # mean absolute error, % of the question's marks
    oral_sample_pct: int = 10          # random share of graded verified attempts put in the oral-check queue
    anchor_gap_pp: float = 20.0        # unsupervised-minus-supervised percentage points that raises a flag
    appeal_days: int = 7               # window to appeal after results
    item_min_attempts: int = 10        # attempts before an item's statistics are judged

    # claude CLI (subscription)
    claude_cli_path: str = "claude"

    # anthropic API
    anthropic_api_key: str = ""

    # OpenAI-compatible (OpenAI, Gemini compat, Mistral, Groq, OpenRouter, Ollama...)
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_json_mode: bool = False
    openai_reasoning_effort: str = ""  # OpenRouter: low | medium | high (stops reasoning models using up the whole reply budget thinking)
    allow_low_tier_models: bool = False  # TRUE = skip the Sonnet-class model floor (e.g. free OpenRouter models). Grading quality is NOT guaranteed.


@lru_cache
def get_settings() -> Settings:
    return Settings()
