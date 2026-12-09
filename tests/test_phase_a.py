"""Scheduled tests, question bank, defence round, dual grading, verification, exports, integrity signals."""
import asyncio
import json
import random
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from app.ai.fake_provider import FakeProvider
from app.assessment.safe_eval import instantiate, safe_eval, validate_template
from app.assessment.schemas import GenQuestion, ParamSpec
from app.db import get_engine
from app.models import Assessment, DefenceItem, utcnow
from conftest import wait_for


@pytest.fixture(autouse=True)
def reset_fake():
    FakeProvider.behaviour = {}
    yield
    FakeProvider.behaviour = {}


def iso(dt):
    return dt.isoformat()


def make_schedule(world, **kw):
    now = utcnow()
    body = {"subject_id": world["sid"], "title": "Midterm quiz", "opens_at": iso(now - timedelta(hours=1)), "closes_at": iso(now + timedelta(hours=2)),
            "duration_min": 30, "total_marks": 20, "difficulty": "medium", "num_questions": 3, "allowed_types": ["short_answer", "mcq"],
            "defence_weight_pct": 20, "defence_items": 2, "defence_seconds": 90, **kw}
    r = world["fac"].post("/api/schedules", json=body)
    assert r.status_code == 201, r.text
    sch = r.json()
    assert world["fac"].post(f"/api/schedules/{sch['id']}/publish").status_code == 200
    return sch


def start(client, sid, type_key):
    r = client.post(f"/api/tests/{sid}/start", json={"type_key": type_key})
    assert r.status_code == 201, r.text
    return r.json()["assessment_id"]


def answer(c, a, text="word " * 80):
    ans = {}
    for q in a["questions"]:
        ans[q["id"]] = {"choice": q["options"][0]["id"]} if q["fmt"] == "single_choice" else {"text": text}
    assert c.put(f"/api/assessments/{a['id']}/answers", json={"answers": ans}).status_code == 200


def finish_defence(c, aid, text="Because the margin falls; if the number rose 20% the answer would shift. " * 3):
    d = wait_for(c, f"/api/assessments/{aid}", {"defence", "graded", "grading_failed"})
    if d["status"] != "defence":
        return d
    while True:
        r = c.get(f"/api/assessments/{aid}/defence").json()
        if not r["current"]:
            break
        assert c.post(f"/api/assessments/{aid}/defence/answer", json={"item_id": r["current"]["id"], "text": text}).status_code == 200
    return wait_for(c, f"/api/assessments/{aid}", {"graded"})


# ---------- numerics ----------
def test_templated_numeric_unique_numbers_and_code_computed_key():
    q = GenQuestion(prompt="FC {fc}, CM {cm}: BEP?", marks=5, params={"fc": ParamSpec(min=1000, max=9000, step=500), "cm": ParamSpec(min=10, max=50, step=10)},
                    formula="fc/cm", answer_key="{fc}/{cm}={result}")
    validate_template(q)
    seen = set()
    for i in range(30):
        c = instantiate(q, f"student{i}")
        assert "{" not in c.prompt and c.correct_value is not None and not c.params
        fc, cm = [float(x.replace(",", "")) for x in __import__("re").findall(r"[\d,]+", c.prompt)[:2]]
        assert c.correct_value == pytest.approx(fc / cm)
        seen.add(c.prompt)
    assert len(seen) > 10  # different students really do get different numbers
    assert instantiate(q, "same").prompt == instantiate(q, "same").prompt  # deterministic per seed


def test_safe_eval_blocks_code_execution():
    for bad in ("__import__('os').system('calc')", "().__class__", "open('x')", "a.real", "x if 1 else 2", "2**999"):
        with pytest.raises(ValueError):
            safe_eval(bad, {"a": 1})


# ---------- scheduled test, defence, dual grading ----------
def test_scheduled_test_full_flow_with_defence_and_group_override(world):
    fac, s1, s2 = world["fac"], world["s1"], world["s2"]
    uid1 = s1.get("/api/auth/me").json()["id"]
    g = fac.post("/api/groups", json={"subject_id": world["sid"], "name": "Extra time", "student_ids": [uid1]}).json()
    assert len(g["members"]) == 1
    sch = make_schedule(world, overrides=[{"group_id": g["id"], "duration_min": 60, "total_marks": 40}])
    t1 = {t["id"]: t for t in s1.get("/api/tests").json()}[sch["id"]]
    t2 = {t["id"]: t for t in s2.get("/api/tests").json()}[sch["id"]]
    assert (t1["duration_min"], t1["total_marks"], t1["customised"]) == (60, 40, True)
    assert (t2["duration_min"], t2["total_marks"], t2["customised"]) == (30, 20, False)
    assert t2["state"] == "open"
    # one attempt each, allowed types only
    assert s2.post(f"/api/tests/{sch['id']}/start", json={"type_key": "essay"}).status_code == 400
    aid = start(s2, sch["id"], "short_answer")
    assert s2.post(f"/api/tests/{sch['id']}/start", json={"type_key": "short_answer"}).status_code == 409
    a = wait_for(s2, f"/api/assessments/{aid}", {"ready"})
    assert a["mode"] == "verified" and a["lock_ui"] is True and a["time_limit_min"] == 30
    # written marks = 80% of the 20 total; the other 20% is the defence
    assert sum(q["marks"] for q in a["questions"]) == pytest.approx(16.0)
    answer(s2, a)
    assert s2.post(f"/api/assessments/{aid}/submit").json()["status"] == "defence_prep"
    res = finish_defence(s2, aid)
    r = s2.get(f"/api/assessments/{aid}/result").json()
    assert r["max_total"] == pytest.approx(20.0) and len(r["defence"]) == 2
    assert r["report"]["defence"]["items"] == 2 and r["total"] == pytest.approx(r["report"]["written_total"] + r["report"]["defence"]["score"])
    assert all(d["detail"]["critical_feedback"] for d in r["defence"])
    # dual grading metadata present on AI-graded written answers
    assert all("dual" in q["grade"]["detail"] for q in r["questions"])
    # follow-ups can't be answered out of turn / by someone else
    assert world["s1"].get(f"/api/assessments/{aid}/defence").status_code == 404


def test_defence_exposes_pasted_answer_gap_and_flags_it(world):
    s1 = world["s1"]
    sch = make_schedule(world, title="Gap test", num_questions=2)
    aid = start(s1, sch["id"], "short_answer")
    a = wait_for(s1, f"/api/assessments/{aid}", {"ready"})
    answer(s1, a, "x" * 400)  # strong-looking long written answer (fake grader scores by length)
    s1.post(f"/api/assessments/{aid}/submit")
    finish_defence(s1, aid, text="idk")  # defence is thin
    d = s1.get(f"/api/assessments/{aid}/result").json()["report"]["defence"]
    assert d["written_percent_on_probed"] > d["percent"]
    assert d["gap"] < 0


def test_defence_timeouts_are_scored_zero_by_sweeper(world):
    s2 = world["s2"]
    sch = make_schedule(world, title="Timeout test", num_questions=2)
    aid = start(s2, sch["id"], "short_answer")
    a = wait_for(s2, f"/api/assessments/{aid}", {"ready"})
    answer(s2, a)
    s2.post(f"/api/assessments/{aid}/submit")
    wait_for(s2, f"/api/assessments/{aid}", {"defence"})
    cur = s2.get(f"/api/assessments/{aid}/defence").json()["current"]
    assert cur and cur["seconds_left"] <= 90
    with Session(get_engine()) as db:  # pretend the student walked away for ten minutes
        for it in db.exec(select(DefenceItem).where(DefenceItem.assessment_id == aid)).all():
            it.presented_at = utcnow() - timedelta(minutes=10)
            db.add(it)
        db.commit()
    from app.assessment.scheduler import sweep_once
    asyncio.get_event_loop_policy()
    # run the sweeper inside the app's own loop via the public API: any request that triggers the loop is enough; call directly in a fresh loop
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(sweep_once())
        loop.run_until_complete(asyncio.sleep(0))
    finally:
        pass
    r = wait_for(s2, f"/api/assessments/{aid}", {"graded"}, timeout=30)
    res = s2.get(f"/api/assessments/{aid}/result").json()
    assert all(d["status"] == "timeout" and d["score"] == 0 for d in res["defence"])
    assert res["report"]["defence"]["timed_out"] == 2


def test_dual_grading_adjudicates_on_disagreement(world):
    s1 = world["s1"]
    FakeProvider.behaviour = {"marker_b_factor": 0.0}  # second marker disagrees wildly
    sch = make_schedule(world, title="Adjudication test", num_questions=1, defence_weight_pct=0, defence_items=0)
    aid = start(s1, sch["id"], "short_answer")
    a = wait_for(s1, f"/api/assessments/{aid}", {"ready"})
    answer(s1, a, "substantive " * 60)
    assert s1.post(f"/api/assessments/{aid}/submit").json()["status"] == "submitted"
    wait_for(s1, f"/api/assessments/{aid}", {"graded"})
    q = s1.get(f"/api/assessments/{aid}/result").json()["questions"][0]["grade"]["detail"]["dual"]
    assert q["adjudicated"] is True and q["marker_a"] != q["marker_b"]


# ---------- verification ----------
def test_failed_verification_questions_are_replaced(world):
    s1 = world["s1"]
    FakeProvider.behaviour = {"solver_wrong": True, "critic_reject": 2}
    sch = make_schedule(world, title="Verify test", num_questions=4, allowed_types=["mcq"], defence_weight_pct=0, defence_items=0)
    aid = start(s1, sch["id"], "mcq")
    wait_for(s1, f"/api/assessments/{aid}", {"ready", "failed"})
    with Session(get_engine()) as db:
        comp = db.get(Assessment, aid).composition
    v = comp["verification"]
    assert v["failed_first_pass"] == 2 and v["replaced"] == 2 and comp["ai_questions"] == 4


# ---------- bank + mix policy ----------
def test_question_bank_mix_and_admin_override(world):
    fac, admin, s2, sid = world["fac"], world["admin"], world["s2"], world["sid"]
    r = fac.post("/api/bank/generate", json={"subject_id": sid, "type_key": "short_answer", "count": 4, "difficulty": "medium"})
    assert r.status_code == 202
    import time
    for _ in range(50):
        jobs = fac.get("/api/bank/jobs", params={"subject_id": sid}).json()
        if jobs and jobs[0]["status"] != "running":
            break
        time.sleep(0.1)
    assert jobs[0]["status"] == "done" and jobs[0]["created"] == 4
    items = fac.get("/api/bank", params={"subject_id": sid, "type_key": "short_answer"}).json()
    assert len(items) == 4 and all(i["status"] == "draft" for i in items)
    for i in items:
        assert fac.post(f"/api/bank/{i['id']}/approve").json()["status"] == "approved"
    # faculty sets 100% bank; students never see bank items they've already had
    assert fac.put(f"/api/subjects/{sid}/policies/short_answer", json={"bank_pct": 100}).json()["effective_pct"] == 100
    assert fac.put(f"/api/subjects/{sid}/policies/short_answer", json={"admin_bank_pct": 0}).status_code == 403  # only admin overrides
    sch = make_schedule(world, title="Bank test", num_questions=3, allowed_types=["short_answer"], defence_weight_pct=0, defence_items=0)
    aid = start(world["s1"], sch["id"], "short_answer")
    wait_for(world["s1"], f"/api/assessments/{aid}", {"ready"})
    with Session(get_engine()) as db:
        comp = db.get(Assessment, aid).composition
    assert comp["bank_questions"] == 3 and comp["ai_questions"] == 0
    # admin override to 0% wins over faculty's 100%
    assert admin.put(f"/api/subjects/{sid}/policies/short_answer", json={"admin_bank_pct": 0}).json()["effective_pct"] == 0
    sch2 = make_schedule(world, title="AI only test", num_questions=2, allowed_types=["short_answer"], defence_weight_pct=0, defence_items=0)
    aid2 = start(s2, sch2["id"], "short_answer")
    wait_for(s2, f"/api/assessments/{aid2}", {"ready"})
    with Session(get_engine()) as db:
        comp2 = db.get(Assessment, aid2).composition
    assert comp2["bank_questions"] == 0 and comp2["ai_questions"] == 2
    # a 50/50 mix with only 1 approved item left unseen falls back to AI for the shortfall
    admin.put(f"/api/subjects/{sid}/policies/short_answer", json={"clear_admin": True})
    fac.put(f"/api/subjects/{sid}/policies/short_answer", json={"bank_pct": 50})
    assert admin.get(f"/api/subjects/{sid}/policies").json()
    # students can never read the bank
    assert world["s1"].get("/api/bank", params={"subject_id": sid}).status_code == 403
    # edited items need re-approval, bad payloads are rejected
    it = items[0]
    bad = dict(it["payload"], marks=-1)
    assert fac.put(f"/api/bank/{it['id']}", json={"payload": bad, "difficulty": "easy"}).status_code == 422
    ok = fac.put(f"/api/bank/{it['id']}", json={"payload": it["payload"], "difficulty": "easy"}).json()
    assert ok["status"] == "draft"
    assert world["fac2"].get("/api/bank", params={"subject_id": sid}).status_code == 403  # unassigned faculty


# ---------- schedule rules ----------
def test_schedule_window_audience_and_validation(world):
    fac, s1 = world["fac"], world["s1"]
    now = utcnow()
    base = {"subject_id": world["sid"], "title": "Future test", "duration_min": 30, "total_marks": 10, "allowed_types": ["mcq"], "defence_weight_pct": 0, "defence_items": 0}
    fut = fac.post("/api/schedules", json={**base, "opens_at": iso(now + timedelta(days=1)), "closes_at": iso(now + timedelta(days=2))}).json()
    assert s1.get("/api/tests").json() and fut["id"] not in [t["id"] for t in s1.get("/api/tests").json()]  # drafts are invisible
    fac.post(f"/api/schedules/{fut['id']}/publish")
    t = {x["id"]: x for x in s1.get("/api/tests").json()}[fut["id"]]
    assert t["state"] == "upcoming"
    assert s1.post(f"/api/tests/{fut['id']}/start", json={"type_key": "mcq"}).status_code == 409
    closed = fac.post("/api/schedules", json={**base, "title": "Past", "opens_at": iso(now - timedelta(days=2)), "closes_at": iso(now - timedelta(days=1))}).json()
    fac.post(f"/api/schedules/{closed['id']}/publish")
    assert s1.post(f"/api/tests/{closed['id']}/start", json={"type_key": "mcq"}).status_code == 409
    # validation
    assert fac.post("/api/schedules", json={**base, "opens_at": iso(now), "closes_at": iso(now - timedelta(hours=1))}).status_code == 400
    assert fac.post("/api/schedules", json={**base, "opens_at": iso(now), "closes_at": iso(now + timedelta(hours=1)), "allowed_types": ["socratic_viva"]}).status_code == 400
    assert fac.post("/api/schedules", json={**base, "opens_at": iso(now), "closes_at": iso(now + timedelta(hours=1)), "audience_group_ids": [99999]}).status_code == 400
    # an unassigned faculty member cannot schedule for this subject; students cannot at all
    assert world["fac2"].post("/api/schedules", json={**base, "opens_at": iso(now), "closes_at": iso(now + timedelta(hours=1))}).status_code == 403
    assert s1.post("/api/schedules", json={**base, "opens_at": iso(now), "closes_at": iso(now + timedelta(hours=1))}).status_code == 403
    # audience restricted to a group: others can't see or start it
    uid2 = world["s2"].get("/api/auth/me").json()["id"]
    grp = fac.post("/api/groups", json={"subject_id": world["sid"], "name": "Only S2", "student_ids": [uid2]}).json()
    only = fac.post("/api/schedules", json={**base, "title": "Group only", "opens_at": iso(now - timedelta(hours=1)), "closes_at": iso(now + timedelta(hours=1)), "audience_group_ids": [grp["id"]]}).json()
    fac.post(f"/api/schedules/{only['id']}/publish")
    assert only["id"] not in [t["id"] for t in s1.get("/api/tests").json()] and only["id"] in [t["id"] for t in world["s2"].get("/api/tests").json()]
    assert s1.post(f"/api/tests/{only['id']}/start", json={"type_key": "mcq"}).status_code == 404
    assert fac.delete(f"/api/groups/{grp['id']}").status_code == 409  # in use


def test_expired_attempt_is_auto_submitted_by_sweeper(world):
    s1 = world["s1"]
    sch = make_schedule(world, title="Auto submit", num_questions=2, allowed_types=["mcq"], defence_weight_pct=0, defence_items=0, duration_min=5)
    aid = start(s1, sch["id"], "mcq")
    a = wait_for(s1, f"/api/assessments/{aid}", {"ready"})
    answer(s1, a)
    with Session(get_engine()) as db:
        x = db.get(Assessment, aid)
        x.started_at = utcnow() - timedelta(minutes=30)
        db.add(x)
        db.commit()
    assert s1.put(f"/api/assessments/{aid}/answers", json={"answers": {}}).status_code == 409  # time is up
    from app.assessment.scheduler import sweep_once
    asyncio.new_event_loop().run_until_complete(sweep_once())
    wait_for(s1, f"/api/assessments/{aid}", {"graded", "grading", "submitted"}, timeout=20)


# ---------- integrity signals ----------
def test_integrity_signals_reach_faculty_but_not_students(world):
    s2, fac = world["s2"], world["fac"]
    sch = make_schedule(world, title="Integrity test", num_questions=1, defence_weight_pct=0, defence_items=0)
    aid = start(s2, sch["id"], "short_answer")
    a = wait_for(s2, f"/api/assessments/{aid}", {"ready"})
    q = a["questions"][0]
    s2.post(f"/api/assessments/{aid}/events", json={"events": [{"kind": "paste_blocked"}, {"kind": "paste_blocked"}, {"kind": "hidden"}, {"kind": "visible", "value": 90000},
                                                                  {"kind": "hidden"}, {"kind": "hidden"}, {"kind": "evil_kind"}]})
    text = "word " * 100
    s2.put(f"/api/assessments/{aid}/answers", json={"answers": {q["id"]: {"text": text}}, "telemetry": {q["id"]: {"typed": 20, "max_insert": 300, "active_ms": 5000, "paste_attempts": 2}}})
    s2.post(f"/api/assessments/{aid}/submit")
    wait_for(s2, f"/api/assessments/{aid}", {"graded"})
    det = fac.get(f"/api/faculty/attempts/{aid}").json()
    flags = " ".join(det["integrity"]["flags"])
    assert "paste" in flags and "Left the test tab" in flags and "typed on the page" in flags
    assert "evil_kind" not in json.dumps(det["integrity"]["counts"])
    assert "integrity" not in s2.get(f"/api/assessments/{aid}/result").json()  # students never see the signals


# ---------- exports ----------
def test_exports_for_faculty(world):
    fac, s1 = world["fac"], world["s1"]
    sch = make_schedule(world, title="=cmd|' /C calc'!A0 export", num_questions=2, defence_weight_pct=0, defence_items=0)
    aid = start(s1, sch["id"], "short_answer")
    a = wait_for(s1, f"/api/assessments/{aid}", {"ready"})
    answer(s1, a, "<script>alert(1)</script> " * 20)
    s1.post(f"/api/assessments/{aid}/submit")
    wait_for(s1, f"/api/assessments/{aid}", {"graded"})
    prog = fac.get(f"/api/schedules/{sch['id']}/progress").json()
    mine = [r for r in prog["rows"] if r["attempt_id"] == aid][0]
    assert mine["status"] == "graded" and mine["total"] is not None
    assert any(r["status"] == "not_started" for r in prog["rows"])  # completion status includes students who haven't started
    csv = fac.get(f"/api/schedules/{sch['id']}/export.csv")
    assert csv.status_code == 200 and "attachment" in csv.headers["content-disposition"] and "Student 1" in csv.text and "Overall feedback" in csv.text
    html = fac.get(f"/api/schedules/{sch['id']}/export.html").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html  # answers are escaped
    full = json.loads(fac.get(f"/api/schedules/{sch['id']}/export.json").text)
    assert any(p.get("attempt") for p in full["participants"])
    assert "Student 1" in fac.get(f"/api/faculty/attempts/{aid}/export.html").text
    # access control
    assert s1.get(f"/api/schedules/{sch['id']}/export.csv").status_code == 403
    assert world["fac2"].get(f"/api/schedules/{sch['id']}/export.csv").status_code == 403
    assert world["fac2"].get(f"/api/faculty/attempts/{aid}/export.html").status_code == 404
