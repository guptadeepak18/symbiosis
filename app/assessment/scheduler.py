"""In-process sweeper: auto-submits timed-out attempts and times out overdue defence follow-ups, even if the student's browser is gone."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlmodel import Session, select

from ..db import get_engine
from ..models import Assessment, utcnow
from .defence import grade_defence_item, prepare_defence, resolve_timeouts
from .grader import grade_assessment

log = logging.getLogger("symbiosis.sweeper")
_TASKS: set[asyncio.Task] = set()
GRACE = 20  # seconds beyond the deadline before the server submits on the student's behalf


def spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


def begin_grading(a: Assessment, db: Session) -> None:
    """Move a submitted attempt into grading (+ defence if required) and start the jobs. Caller has set a.submitted_at."""
    if a.defence_required:
        a.status = "defence_prep"
        db.add(a)
        db.commit()
        spawn(prepare_defence(a.id))
    else:
        a.status = "submitted"
        db.add(a)
        db.commit()
    spawn(grade_assessment(a.id))


async def sweep_once() -> None:
    now = utcnow()
    with Session(get_engine()) as db:
        for a in db.exec(select(Assessment).where(Assessment.status == "ready", Assessment.time_limit_min.is_not(None), Assessment.started_at.is_not(None))).all():
            if now > a.started_at + timedelta(minutes=a.time_limit_min, seconds=GRACE):
                a.submitted_at = now
                log.info("auto-submitting expired attempt %s", a.id)
                begin_grading(a, db)
    for item_id in resolve_timeouts():
        spawn(grade_defence_item(item_id))


async def sweeper_loop(interval: float = 15.0) -> None:
    while True:
        try:
            await sweep_once()
        except Exception:  # noqa: BLE001
            log.exception("sweeper error")
        await asyncio.sleep(interval)
