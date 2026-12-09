"""Downloadable results for faculty: CSV (summary), JSON (everything), self-contained HTML (print to PDF)."""
from __future__ import annotations

import csv
import html
import io
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlmodel import Session, select

from ..assessment.integrity import integrity_summary
from ..assessment.types import TYPES
from ..db import get_session
from ..deps import require
from ..models import Assessment, Subject, TestSchedule, User
from .assessments import result_payload
from .faculty import my_subject_ids
from .schedules import _get_for_staff, eligible_students, student_group_ids, StudentGroup, GroupMember

router = APIRouter(prefix="/api", tags=["exports"])
Staff = Depends(require("faculty", "admin"))


def schedule_rows(session: Session, s: TestSchedule) -> list[dict]:
    subj = session.get(Subject, s.subject_id)
    attempts = {a.student_id: a for a in session.exec(select(Assessment).where(Assessment.schedule_id == s.id)).all()}
    students = {u.id: u for u in eligible_students(session, s, subj)}
    for uid in attempts:
        students.setdefault(uid, session.get(User, uid))
    gnames = {g.id: g.name for g in session.exec(select(StudentGroup).where(StudentGroup.subject_id == s.subject_id)).all()}
    rows = []
    for u in sorted(students.values(), key=lambda x: x.name.lower()):
        a = attempts.get(u.id)
        gids = student_group_ids(session, u.id, s.subject_id)
        r = {"student_id": u.id, "name": u.name, "email": u.email, "programme": u.programme, "year": u.year, "groups": [gnames[g] for g in gids if g in gnames],
             "status": a.status if a else "not_started", "attempt_id": a.id if a else None, "type_key": a.type_key if a else "",
             "started_at": a.started_at.isoformat() if a and a.started_at else None, "submitted_at": a.submitted_at.isoformat() if a and a.submitted_at else None,
             "minutes_taken": round((a.submitted_at - a.started_at).total_seconds() / 60, 1) if a and a.submitted_at and a.started_at else None,
             "total": a.total if a else None, "max_total": a.max_total if a else None, "percent": (a.report or {}).get("percent") if a else None, "band": a.band if a else "",
             "written": (a.report or {}).get("written_total") if a else None, "defence_score": ((a.report or {}).get("defence") or {}).get("score") if a else None,
             "defence_note": ((a.report or {}).get("defence") or {}).get("note", "") if a else "", "flagged": (a.report or {}).get("flagged", 0) if a else 0,
             "integrity_flags": integrity_summary(session, a)["flags"] if a else [], "comment": (a.report or {}).get("overall_comment", "") if a else "",
             "composition": a.composition if a else {}}
        rows.append(r)
    return rows


def _safe(v):  # neutralise spreadsheet formula injection from student-controlled text
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _download(content: str | bytes, name: str, media: str) -> Response:
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _slug(s: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in s)[:40]


@router.get("/schedules/{sid}/export.csv")
def export_csv(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Student", "Email", "Programme", "Year", "Groups", "Status", "Method", "Started", "Submitted", "Minutes taken", "Written marks", "Defence marks",
                "Total", "Out of", "Percent", "Band", "Items flagged for review", "Defence consistency", "Integrity notes", "Overall feedback"])
    for r in schedule_rows(session, s):
        w.writerow([_safe(x) for x in [r["name"], r["email"], r["programme"], r["year"], ", ".join(r["groups"]), r["status"], TYPES[r["type_key"]].name if r["type_key"] in TYPES else "",
                                       r["started_at"], r["submitted_at"], r["minutes_taken"], r["written"], r["defence_score"], r["total"], r["max_total"], r["percent"], r["band"],
                                       r["flagged"], r["defence_note"], " | ".join(r["integrity_flags"]), r["comment"]]])
    return _download("﻿" + out.getvalue(), f"{_slug(s.title)}_results.csv", "text/csv; charset=utf-8")


def _full(session: Session, s: TestSchedule) -> dict:
    attempts = []
    for r in schedule_rows(session, s):
        item = {"student": {k: r[k] for k in ("name", "email", "programme", "year", "groups")}, "status": r["status"], "integrity_flags": r["integrity_flags"]}
        if r["attempt_id"]:
            item["attempt"] = result_payload(session, session.get(Assessment, r["attempt_id"]), include_student=False)
        attempts.append(item)
    from .schedules import schedule_out
    return {"schedule": schedule_out(s, session), "participants": attempts}


@router.get("/schedules/{sid}/export.json")
def export_json(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    return _download(json.dumps(_full(session, s), indent=2, default=str), f"{_slug(s.title)}_full.json", "application/json")


E = html.escape
CSS = """body{font:14px/1.5 system-ui,Segoe UI,Arial;margin:30px auto;max-width:900px;color:#1c2430}h1{font-size:22px}h2{font-size:17px;border-bottom:2px solid #2f5bd8;padding-bottom:3px;margin-top:34px}
h3{font-size:14px;margin:16px 0 4px}table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid #ccd;padding:5px 8px;text-align:left;vertical-align:top;font-size:13px}th{background:#eef}
.q{border:1px solid #ccd;border-radius:6px;padding:10px 14px;margin:12px 0;page-break-inside:avoid}.m{color:#556}.fb{border-left:3px solid #c0392b;background:#fff8f7;padding:6px 12px;margin:6px 0}
.ok{border-left:3px solid #1a7f4b;background:#f4fbf7;padding:6px 12px;margin:6px 0}pre{white-space:pre-wrap;background:#f6f7f9;padding:8px;border-radius:4px;font:inherit}.pb{page-break-before:always}
.flag{color:#b26a00;font-weight:600}"""


def _q_html(q: dict) -> str:
    g, a, r = q.get("grade"), q.get("answer") or {}, q.get("reveal") or {}
    ans = a.get("text") or a.get("reason") or ""
    if q["fmt"] == "numeric":
        ans = f"Final: {a.get('value', '')}\n{a.get('working', '')}"
    elif q["fmt"] == "ranking":
        names = {i["id"]: i["text"] for i in q.get("items", [])}
        ans = "Order: " + " > ".join(names.get(i, i) for i in a.get("order", [])) + "\n" + a.get("justification", "")
    elif a.get("choice"):
        ans = f"Chose {a['choice']}" + (f" (confidence {a['confidence']}%)" if a.get("confidence") else "") + (f"\n{a.get('reason', '')}" if a.get("reason") else "")
    d = (g or {}).get("detail", {})
    crit = "".join(f"<tr><td>{E(c['criterion'])}</td><td>{c['score']}/{c['max']}</td><td>{E(c.get('evidence') or '')} {E(c.get('comment') or '')}</td></tr>" for c in d.get("criteria", []))
    exhibit = f"<pre>{E(q.get('exhibit') or '')}</pre>" if q.get("exhibit") else ""
    opts = "".join(f"<div>{E(o['id'])}. {E(o['text'])}{' ✓' if o['id'] == r.get('correct_option') else ''}</div>" for o in q.get("options", []))
    fb = f"<div class='fb'><b>Feedback:</b> {E(d['critical_feedback'])}</div>" if d.get("critical_feedback") else ""
    ov = f"<div class='ok'><b>Faculty adjusted:</b> {E(str(g['override_score']))} — {E(g.get('override_comment') or '')}</div>" if g and g.get("override_score") is not None else ""
    return (f"<div class='q'><div class='m'>Q{q['position']} · {E(q.get('topic') or '')} · {q['source'] if 'source' in q else ''}</div><b>{E(q['prompt'])}</b>{exhibit}{opts}"
            f"<h3>Answer</h3><pre>{E(ans or '(none)')}</pre><h3>Marks: {g['score'] if g else '–'} / {q['marks']}</h3>"
            + (f"<table><tr><th>Criterion</th><th>Marks</th><th>Evidence / comment</th></tr>{crit}</table>" if crit else "") + fb
            + (f"<div class='ok'><b>How to improve:</b> {E(d['how_to_improve'])}</div>" if d.get("how_to_improve") else "") + ov
            + (f"<details><summary>Model answer</summary><pre>{E(r.get('answer_key') or '')}</pre></details>" if r.get("answer_key") else "") + "</div>")


def attempt_html(p: dict, flags: list[str], heading: str = "") -> str:
    rep = p.get("report") or {}
    st = p.get("student") or {}
    out = [f"<h2>{E(heading or st.get('name', ''))}</h2><p class='m'>{E(p['subject'])} · {E(p['type_name'])} · {E(p['difficulty'])} · status {E(p['status'])}</p>"]
    out.append(f"<p><b>Total: {p.get('total')} / {p.get('max_total')}</b> ({rep.get('percent', '')}%) — {E(p.get('band') or '')}</p>")
    if rep.get("overall_comment"):
        out.append(f"<p>{E(rep['overall_comment'])}</p>")
    if rep.get("priorities"):
        out.append("<b>Study priorities</b><ol>" + "".join(f"<li>{E(x)}</li>" for x in rep["priorities"]) + "</ol>")
    if flags:
        out.append("<p class='flag'>Integrity notes (flag-only, for faculty judgement): " + E(" | ".join(flags)) + "</p>")
    for q in p.get("questions", []):
        out.append(_q_html(q))
    if p.get("defence"):
        out.append("<h3>Defence follow-ups</h3>" + "".join(
            f"<div class='q'><b>{E(d['prompt'])}</b><pre>{E(d['answer'] or '(no answer)')}</pre><b>{d['score']} / {d['marks']}</b> ({E(d['status'])})"
            f"<div class='fb'>{E((d.get('detail') or {}).get('critical_feedback') or '')}</div></div>" for d in p["defence"]))
    return "".join(out)


@router.get("/schedules/{sid}/export.html")
def export_html(sid: int, user: User = Staff, session: Session = Depends(get_session)):
    s = _get_for_staff(sid, user, session)
    rows = schedule_rows(session, s)
    body = [f"<h1>{E(s.title)}</h1><p class='m'>{E(session.get(Subject, s.subject_id).name)} · {s.duration_min} min · {s.total_marks} marks · opens {s.opens_at:%d %b %Y %H:%M} UTC</p>",
            "<table><tr><th>Student</th><th>Status</th><th>Method</th><th>Marks</th><th>%</th><th>Band</th><th>Flags</th></tr>"
            + "".join(f"<tr><td>{E(r['name'])}</td><td>{E(r['status'])}</td><td>{E(TYPES[r['type_key']].name if r['type_key'] in TYPES else '')}</td><td>{r['total'] if r['total'] is not None else ''}"
                      f"{('/' + str(r['max_total'])) if r['max_total'] else ''}</td><td>{r['percent'] if r['percent'] is not None else ''}</td><td>{E(r['band'])}</td>"
                      f"<td class='flag'>{len(r['integrity_flags']) or ''}</td></tr>" for r in rows) + "</table>"]
    for r in rows:
        if r["attempt_id"]:
            p = result_payload(session, session.get(Assessment, r["attempt_id"]), include_student=True)
            body.append("<div class='pb'></div>" + attempt_html(p, r["integrity_flags"]))
    return _download(f"<!doctype html><meta charset='utf-8'><title>{E(s.title)}</title><style>{CSS}</style>" + "".join(body), f"{_slug(s.title)}_report.html", "text/html; charset=utf-8")


@router.get("/faculty/attempts/{aid}/export.html")
def export_attempt(aid: int, user: User = Staff, session: Session = Depends(get_session)):
    a = session.get(Assessment, aid)
    if not a or a.subject_id not in my_subject_ids(user, session):
        raise HTTPException(404, "Attempt not found")
    p = result_payload(session, a, include_student=True)
    page = f"<!doctype html><meta charset='utf-8'><title>Attempt {aid}</title><style>{CSS}</style>" + attempt_html(p, integrity_summary(session, a)["flags"])
    return _download(page, f"attempt_{aid}.html", "text/html; charset=utf-8")
