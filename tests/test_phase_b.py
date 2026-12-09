"""Phase B: mastery map, spaced re-tests, predict-your-score, feedback uptake, faculty insights, additive migration."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlmodel import Session, SQLModel, select

from app.assessment.mastery import assess_topic, due_topic_ids, match_topic
from app.db import add_missing_columns, get_engine
from app.main import app
from app.models import Assessment, SyllabusTopic, UptakeLoop, utcnow
from conftest import wait_for

NOW = datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)


def ev(days_ago, pct, type_key="mcq", mode="practice"):
    return {"at": NOW - timedelta(days=days_ago), "percent": pct, "type_key": type_key, "mode": mode}


# ---------- pure rules ----------
def test_mastery_rules():
    assert assess_topic([], NOW)["status"] == "not_started"
    assert assess_topic([ev(1, 20)], NOW)["status"] == "weak"
    assert assess_topic([ev(1, 55)], NOW)["status"] == "developing"
    # a single pass in practice is not enough
    assert assess_topic([ev(1, 90)], NOW)["status"] == "developing"
    # two practice passes, still not mastered (no unassisted evidence)
    r = assess_topic([ev(8, 90, "mcq"), ev(1, 85, "short_answer")], NOW)
    assert r["status"] == "secure" and any("Verified" in x for x in r["reasons"])
    # same day, same format never counts as mastery however high
    assert assess_topic([ev(0.1, 95, "mcq", "verified"), ev(0.05, 99, "mcq", "verified")], NOW)["status"] == "secure"
    # different days + different formats + unassisted + latest pass
    ok = [ev(10, 80, "mcq"), ev(2, 85, "short_answer", "retest")]
    assert assess_topic(ok, NOW)["status"] == "mastered"
    # mastery is lost if the latest result fails
    assert assess_topic(ok + [ev(0.5, 30, "numerical", "retest")], NOW)["status"] == "weak"
    # AI-pasted-then-collapsed pattern: passes only in practice, fails when unassisted
    assert assess_topic([ev(10, 95), ev(5, 95, "short_answer"), ev(1, 45, "mcq", "retest")], NOW)["status"] == "developing"


def test_spaced_schedule_and_due():
    one = assess_topic([ev(2, 80, "mcq", "verified")], NOW)          # 1 pass -> next in 3 days
    assert one["due"] is False and (one["due_at"] - (NOW - timedelta(days=2))).days == 3
    assert assess_topic([ev(4, 80, "mcq", "verified")], NOW)["due"] is True
    two = assess_topic([ev(20, 80), ev(8, 80, "short_answer", "verified")], NOW)  # 2 passes -> 7 days
    assert (two["due_at"] - (NOW - timedelta(days=8))).days == 7 and two["due"] is True
    fail = assess_topic([ev(3, 30)], NOW)                              # failed -> retry after 2 days
    assert fail["due"] is True
    m = {"topics": [{"topic_id": 1, "status": "developing", "due": True, "due_at": "2026-06-01"}, {"topic_id": 2, "status": "weak", "due": True, "due_at": "2026-06-10"},
                    {"topic_id": 3, "status": "secure", "due": False, "due_at": "2026-07-30"}, {"topic_id": 4, "status": "not_started", "due": False, "due_at": None}]}
    assert due_topic_ids(m) == [2, 1]  # weakest first, never untouched/undue topics


def test_match_topic():
    ts = [SyllabusTopic(id=1, subject_id=1, unit_no=1, title="Segmentation, Targeting, Positioning"), SyllabusTopic(id=2, subject_id=1, unit_no=2, title="Pricing strategies")]
    assert match_topic("segmentation targeting positioning", ts).id == 1
    assert match_topic("Pricing", ts).id == 2
    assert match_topic("Unit 2 - something", ts).id == 2
    assert match_topic("Quantum chromodynamics", ts) is None and match_topic("", ts) is None


def test_additive_migration():
    eng = create_engine("sqlite://")
    SQLModel.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE assessment DROP COLUMN predicted_percent"))
        c.execute(text("ALTER TABLE uptakeloop DROP COLUMN plan_text"))
    added = add_missing_columns(eng)
    assert "assessment.predicted_percent" in added and "uptakeloop.plan_text" in added
    cols = {c["name"] for c in inspect(eng).get_columns("uptakeloop")}
    assert "plan_text" in cols and add_missing_columns(eng) == []  # idempotent


# ---------- end-to-end ----------
@pytest.fixture(scope="module")
def stu(world):
    c = TestClient(app)
    c.__enter__()
    r = c.post("/api/auth/register", json={"email": "phaseb@uni.edu", "name": "Bea Learner", "password": "StudentPass1!", "programme": "MBA", "year": 1})
    assert r.status_code == 200, r.text
    return c


def take(c, sid, text, predict=None, type_key="short_answer", n=2):
    r = c.post("/api/assessments", json={"subject_id": sid, "type_key": type_key, "difficulty": "medium", "num_questions": n})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    a = wait_for(c, f"/api/assessments/{aid}", ("ready",))
    c.put(f"/api/assessments/{aid}/answers", json={"answers": {q["id"]: {"text": text} for q in a["questions"]}})
    body = {"predicted_percent": predict} if predict is not None else None
    assert c.post(f"/api/assessments/{aid}/submit", json=body).status_code == 200
    wait_for(c, f"/api/assessments/{aid}", ("graded",))
    return aid


def test_predict_calibration_mastery_and_uptake(world, stu):
    sid = world["sid"]
    bad = take(stu, sid, "tiny", predict=85)           # over-confident, weak answer
    good = take(stu, sid, "x" * 400, predict=70)       # under-confident, strong answer
    cal = stu.get("/api/calibration", params={"subject_id": sid}).json()
    assert cal["n"] == 2 and cal["points"][0]["predicted"] == 85 and cal["points"][0]["gap"] > 50 and cal["points"][1]["gap"] < 0
    assert "pattern shows after 3" in cal["label"]
    assert stu.post(f"/api/assessments/{good}/submit", json={"predicted_percent": 150}).status_code in (409, 422)
    res = stu.get(f"/api/assessments/{bad}/result").json()
    assert res["predicted_percent"] == 85

    m = stu.get(f"/api/mastery/{sid}").json()
    by = {t["title"]: t for t in m["topics"]}
    assessed = [x for x in by.values() if x["status"] != "not_started"]  # bank-drawn questions may cover only one topic
    assert len(by) == 2 and assessed and all(x["status"] in ("weak", "developing", "secure") for x in assessed) and m["calibration"]["n"] == 2
    assert stu.get("/api/mastery").json()[0]["subject_id"] == sid

    # ---- feedback uptake on the weak attempt ----
    up = {}
    for _ in range(100):
        up = stu.get(f"/api/assessments/{bad}/uptake").json()
        if up["status"] == "ready":
            break
        import time; time.sleep(0.1)
    assert up["status"] == "ready" and up["original_percent"] < 75 and "retry" not in up  # re-try stays hidden until the plan is written
    assert stu.post(f"/api/assessments/{bad}/uptake/retry", json={"answer": "x"}).status_code == 409
    assert stu.post(f"/api/assessments/{bad}/uptake/plan", json={"plan_text": "do better"}).status_code == 422
    plan = stu.post(f"/api/assessments/{bad}/uptake/plan", json={"plan_text": "I will apply each framework to the numbers in the case instead of defining it."}).json()
    assert plan["status"] == "plan_saved" and "prompt" in plan["retry"] and "key_points" not in plan["retry"]
    assert stu.post(f"/api/assessments/{bad}/uptake/retry", json={"answer": "y" * 300}).status_code == 200
    done = wait_for(stu, f"/api/assessments/{bad}/uptake", ("graded",))
    assert done["retry_percent"] == 100 and done["improvement"] == pytest.approx(100 - done["original_percent"], abs=0.2) and len(done["key_points"]) == 3
    assert stu.get(f"/api/assessments/{bad}/result").json()["uptake"]["status"] == "graded"
    # the strong attempt had nothing to fix
    import time
    for _ in range(50):
        g = stu.get(f"/api/assessments/{good}/uptake").json()
        if g["status"] != "preparing":
            break
        time.sleep(0.1)
    assert g["status"] == "not_needed"
    # other students cannot read it
    assert world["s2"].get(f"/api/assessments/{bad}/uptake").status_code == 404


def test_retest_flow(world, stu):
    sid = world["sid"]
    # make the earlier evidence old enough that re-tests are due
    me = stu.get("/api/auth/me").json()
    with Session(get_engine()) as db:
        for a in db.exec(select(Assessment).where(Assessment.student_id == me["id"])).all():
            a.submitted_at = utcnow() - timedelta(days=10)
            db.add(a)
        db.commit()
    due_before = stu.get(f"/api/mastery/{sid}").json()
    assert due_before["due_count"] >= 1
    r = stu.post(f"/api/mastery/{sid}/retest", json={})
    assert r.status_code == 201, r.text
    rt = r.json()
    a = wait_for(stu, f"/api/assessments/{rt['id']}", ("ready",))
    assert a["lock_ui"] is True and a["time_limit_min"] == 15 and a["mode"] == "retest" and a["title"].startswith("Re-test")
    assert stu.post(f"/api/mastery/{sid}/retest", json={}).status_code == 409  # finish the open one first
    stu.put(f"/api/assessments/{rt['id']}/answers", json={"answers": {q["id"]: {"text": "z" * 400, "reason": "z" * 200, "working": "z" * 200, "choice": (q.get("options") or [{}])[0].get("id", "")} for q in a["questions"]}})
    assert stu.post(f"/api/assessments/{rt['id']}/submit", json={"predicted_percent": 80}).status_code == 200
    wait_for(stu, f"/api/assessments/{rt['id']}", ("graded",))
    with Session(get_engine()) as db:
        assert db.exec(select(UptakeLoop).where(UptakeLoop.assessment_id == rt["id"])).first() is None  # re-tests don't spawn another uptake loop
    assert rt["type_key"] != "short_answer"  # format rotates away from what the student already used on these topics
    assert stu.post(f"/api/mastery/{sid}/retest", json={"topic_ids": [999999]}).status_code == 400
    assert world["fac"].post(f"/api/mastery/{sid}/retest", json={}).status_code == 403


def test_insights_for_faculty(world, stu):
    sid, fac = world["sid"], world["fac"]
    d = fac.get(f"/api/insights/{sid}").json()
    assert d["n_students"] >= 1 and len(d["topics"]) == 2 and any(t["students"] for t in d["topics"])
    assert d["uptake"]["with_weak_point"] >= 1 and d["uptake"]["retry_done"] >= 1 and d["uptake"]["avg_improvement"] > 0
    assert d["digest"] is None
    dg = fac.post(f"/api/insights/{sid}/digest").json()
    assert dg["themes"] and all(0 < t["share_pct"] <= 100 for t in dg["themes"]) and not any(t["theme"] == "Invented theme" for t in dg["themes"])  # invented ids are dropped
    assert fac.get(f"/api/insights/{sid}").json()["digest"]["themes"]
    helpers = d["students_needing_help"]
    assert all("reasons" in h for h in helpers)
    me = stu.get("/api/auth/me").json()
    sm = fac.get(f"/api/insights/{sid}/students/{me['id']}").json()
    assert sm["student"]["name"] == "Bea Learner" and len(sm["topics"]) == 2
    # access control
    assert world["fac2"].get(f"/api/insights/{sid}").status_code == 404
    assert stu.get(f"/api/insights/{sid}").status_code == 403
    assert world["admin"].get(f"/api/insights/{sid}").status_code == 200
