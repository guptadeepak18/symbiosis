"""Flag-only integrity signals for faculty. Nothing here ever changes a mark."""
from __future__ import annotations

from collections import Counter

from sqlmodel import Session, select

from ..models import Answer, Assessment, AttemptEvent, Question


def _mmss(ms: int) -> str:
    s = int(ms / 1000)
    return f"{s // 60}m{s % 60:02d}s"


def integrity_summary(db: Session, a: Assessment) -> dict:
    ev = db.exec(select(AttemptEvent).where(AttemptEvent.assessment_id == a.id)).all()
    counts = Counter(e.kind for e in ev)
    hidden_ms = sum(e.value for e in ev if e.kind == "visible")  # 'visible' events carry how long the page had been hidden
    flags: list[str] = []
    if counts["paste_blocked"]:
        flags.append(f"Tried to paste {counts['paste_blocked']} time(s) (blocked).")
    if counts["copy_blocked"] or counts["contextmenu_blocked"] or counts["key_blocked"]:
        flags.append(f"Tried to copy/right-click/use blocked shortcuts {counts['copy_blocked'] + counts['contextmenu_blocked'] + counts['key_blocked']} time(s).")
    if counts["hidden"] >= 3 or hidden_ms > 60000:
        flags.append(f"Left the test tab/window {counts['hidden']} time(s), {_mmss(hidden_ms)} in total.")
    per_q = {}
    qs = {q.id: q for q in db.exec(select(Question).where(Question.assessment_id == a.id)).all()}
    for ans in db.exec(select(Answer).where(Answer.question_id.in_(list(qs) or [0]))).all():
        t = ans.telemetry or {}
        c = ans.content or {}
        final = len(str(c.get("text") or c.get("working") or c.get("reason") or c.get("justification") or ""))
        typed, big, active = int(t.get("typed", 0)), int(t.get("max_insert", 0)), int(t.get("active_ms", 0))
        pos = qs[ans.question_id].position
        per_q[ans.question_id] = {"position": pos, "final_chars": final, "typed_chars": typed, "max_insert": big, "active_s": round(active / 1000), "paste_attempts": int(t.get("paste_attempts", 0))}
        if final >= 200 and typed < 0.5 * final:
            flags.append(f"Q{pos}: only {typed} of {final} characters were typed on the page (the rest arrived another way).")
        elif big > 80:
            flags.append(f"Q{pos}: a single {big}-character insertion (not typed).")
        if final >= 300 and active > 0 and final / (active / 1000) > 8:
            flags.append(f"Q{pos}: {final} characters in {round(active / 1000)}s of active typing time (unusually fast).")
    d = (a.report or {}).get("defence")
    if d and d.get("concern"):
        flags.append(f"Defence ({d['percent']}%) far weaker than the written answers on the same questions ({d['written_percent_on_probed']}%).")
    if d and d.get("timed_out"):
        flags.append(f"{d['timed_out']} follow-up question(s) timed out.")
    return {"counts": dict(counts), "hidden_ms": hidden_ms, "flags": flags, "per_question": per_q}
