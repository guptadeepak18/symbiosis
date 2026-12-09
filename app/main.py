import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select

from .ai.service import check_model_policy
from .config import get_settings
from .db import get_engine, init_db
from .models import Assessment, User
from .assessment.scheduler import sweeper_loop
from .routers import admin, assessments, auth, bank, blueprint, exports, quality, review, faculty, learning, schedules, subjects
from .security import hash_password

log = logging.getLogger("symbiosis")
STATIC = Path(__file__).resolve().parent.parent / "static"


def ensure_admin() -> None:
    s = get_settings()
    if not s.admin_password:
        return
    with Session(get_engine()) as session:
        if session.exec(select(User).where(User.role == "admin")).first():
            return
        session.add(User(email=s.admin_email.lower(), name=s.admin_name, role="admin", password_hash=hash_password(s.admin_password)))
        session.commit()
        log.info("Created initial admin %s", s.admin_email)


def recover_stuck_jobs() -> None:
    """Background jobs die with the process; mark anything left in-flight as failed so the user can retry."""
    with Session(get_engine()) as session:
        for a in session.exec(select(Assessment).where(Assessment.status.in_(["generating", "grading", "submitted", "defence_prep"]))).all():
            if a.status == "generating":
                a.status, a.error = "failed", "Server restarted while generating. Please retry."
            elif a.status == "defence_prep":  # don't strand the student: skip the follow-ups and grade the written work
                a.status, a.defence_required = "grading_failed", False
                a.error = "Server restarted while preparing follow-up questions. Please retry grading."
            else:
                a.status, a.error = "grading_failed", "Server restarted while grading. Please retry."
            session.add(a)
        session.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    logging.basicConfig(level=logging.INFO)
    if get_settings().allow_low_tier_models:
        log.warning("ALLOW_LOW_TIER_MODELS is on: the Sonnet-class model floor is NOT enforced.")
    problems = check_model_policy()
    if problems:  # fail fast: never silently run generation/grading on a weaker model
        raise RuntimeError("AI model policy violated:\n - " + "\n - ".join(problems))
    init_db()
    ensure_admin()
    recover_stuck_jobs()
    sweeper = asyncio.create_task(sweeper_loop())
    try:
        yield
    finally:
        sweeper.cancel()


app = FastAPI(title="Symbiosis", version="0.1.0", lifespan=lifespan)
for r in (auth.router, subjects.router, assessments.router, schedules.router, bank.router, blueprint.router, quality.router, review.router, learning.router, faculty.router, exports.router, admin.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
