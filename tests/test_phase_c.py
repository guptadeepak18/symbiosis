"""Phase C: blueprint + course pack, gold-set gate, item analysis, oral queue, anchor sessions, appeals, migrations."""
import time
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from app.assessment.blueprint import coverage_report, select_pack_excerpts
from app.assessment.prompts import build_generation_prompt, build_grading_prompt
from app.assessment.types import get_type
from app.db import get_engine
from app.models import Assessment, BankItem, utcnow
from conftest import wait_for


# ---------------- C1: blueprint + course pack ----------------
def test_coverage_report_pure():
    outs = [{"id": 1, "code": "LO1", "text": "a", "bloom": "apply", "status": "approved"}, {"id": 2, "code": "LO2", "text": "b", "bloom": "evaluate", "status": "approved"},
            {"id": 3, "code": "LO3", "text": "c", "bloom": "apply", "status": "draft"}]
    items = [{"outcome_id": 1, "bloom": "apply"}] * 3 + [{"outcome_id": 2, "bloom": "Analyse"}] + [{"outcome_id": None, "bloom": ""}]
    r = coverage_report(outs, items, {"apply": 50, "analyze": 50}, 3)
    by = {o["code"]: o for o in r["outcomes"]}
    assert set(by) == {"LO1", "LO2"} and by["LO1"]["ok"] and not by["LO2"]["ok"]  # drafts are not part of the blueprint
    assert r["untagged"] == 1 and not r["complete"]
    assert any("LO2 has 1" in g for g in r["gaps"]) and any("not tagged" in g for g in r["gaps"])
    off = {b["level"]: b["off"] for b in r["bloom"]}
    assert off["apply"] and off["analyze"]  # 75/25 against 50/50 targets
    ok = coverage_report(outs[:1], items[:3], {"apply": 100}, 3)
    assert ok["complete"] and ok["gaps"] == []
    assert any("add up to" in g for g in coverage_report(outs[:1], items[:3], {"apply": 60}, 3)["gaps"])


def test_pack_selection_prefers_relevant_and_respects_budget():
    docs = [{"title": "Tata Nano case", "kind": "case", "text": "pricing and positioning of a low cost car " * 80},
            {"title": "Lecture 3 - cash flows", "kind": "lecture", "text": "discounting and NPV " * 200},
            {"title": "Misc", "kind": "other", "text": "unrelated words entirely " * 50}]
    sel = select_pack_excerpts(docs, ["Pricing strategies", "Positioning"], budget=3000, per_doc=2500)
    assert sel[0]["title"] == "Tata Nano case" and sum(len(d["text"]) for d in sel) <= 3000 + 1
    assert all(d["title"] != "Misc" for d in sel)


def test_prompts_carry_blueprint_pack_and_anchors():
    atype = get_type("short_answer")
    p = build_generation_prompt(atype=atype, subject_name="Mkt", programme="MBA", year=1, topics=[], syllabus_excerpt="s", difficulty="medium", count=2, guidance="",
                                recent_prompts=[], outcomes=[{"code": "LO1", "bloom": "apply", "text": "Apply STP"}], pack=[{"title": "Nano case", "kind": "case", "text": "Tata launched..."}])
    assert "LO1 [apply]: Apply STP" in p and "=== Nano case (case) ===" in p and "pack_refs" in p
    g = build_grading_prompt(question={"prompt": "Q", "marks": 5, "fmt": "text", "rubric": [{"criterion": "A", "max_marks": 5}], "answer_key": "k"}, answer_text="ans", facts=[], nonce="n", grading_guidance="",
                             anchors=[{"question": "Other Q", "answer": "Other A", "percent": 40}])
    assert "Faculty score: 40%" in g and "OTHER questions" in g


@pytest.fixture(scope="module")
def faculty_subject(world):
    return world["sid"], world["fac"], world["fac2"], world["s1"], world["admin"]


def test_blueprint_and_pack_flow(faculty_subject):
    sid, fac, fac2, s1, admin = faculty_subject
    made = fac.post(f"/api/subjects/{sid}/outcomes/propose").json()
    assert len(made) >= 2 and all(o["status"] == "draft" and o["code"].startswith("LO") for o in made)
    for o in made[:2]:
        r = fac.put(f"/api/outcomes/{o['id']}", json={"text": o["text"], "bloom": o["bloom"], "topic_id": o["topic_id"], "status": "approved"})
        assert r.status_code == 200
    assert fac.post(f"/api/subjects/{sid}/outcomes", json={"text": "Hi", "bloom": "apply"}).status_code == 422
    assert fac.post(f"/api/subjects/{sid}/outcomes", json={"text": "Explain segmentation bases", "bloom": "wizardry"}).status_code == 422
    bp = fac.put(f"/api/subjects/{sid}/blueprint", json={"bloom_targets": {"apply": 60, "analyse": 40}, "min_items_per_outcome": 2})
    assert bp.status_code == 200 and bp.json()["coverage"]["outcomes"]
    # AI drafts tagged to a target outcome land in the bank with outcome + Bloom
    lo = made[0]
    jid = fac.post("/api/bank/generate", json={"subject_id": sid, "type_key": "short_answer", "count": 2, "difficulty": "medium", "outcome_id": lo["id"]}).json()["job_id"]
    t0 = time.time()
    while time.time() - t0 < 20:
        jobs = fac.get(f"/api/bank/jobs?subject_id={sid}").json()
        if any(j["id"] == jid and j["status"] == "done" for j in jobs):
            break
        time.sleep(0.1)
    items = [i for i in fac.get(f"/api/bank?subject_id={sid}&type_key=short_answer").json() if i["outcome_id"] == lo["id"]]
    assert len(items) == 2 and all(i["bloom"] == lo["bloom"] for i in items)
    for i in items:
        assert fac.post(f"/api/bank/{i['id']}/approve").status_code == 200
    cov = fac.get(f"/api/subjects/{sid}/blueprint").json()["coverage"]
    row = next(o for o in cov["outcomes"] if o["id"] == lo["id"])
    assert row["items"] == 2 and row["ok"]  # min_items_per_outcome = 2
    # re-tag an item, with validation
    assert fac.put(f"/api/bank/{items[0]['id']}/tag", json={"outcome_id": 999999, "bloom": "apply"}).status_code == 422
    assert fac.put(f"/api/bank/{items[0]['id']}/tag", json={"outcome_id": lo["id"], "bloom": "evaluate"}).status_code == 200
    # access control
    assert fac2.get(f"/api/subjects/{sid}/blueprint").status_code == 403
    assert s1.get(f"/api/subjects/{sid}/blueprint").status_code == 403
    assert admin.get(f"/api/subjects/{sid}/blueprint").status_code == 200

    # course pack CRUD + grounding reaches the generator
    d = fac.post(f"/api/subjects/{sid}/pack", json={"title": "Nano case", "kind": "case", "text": "Tata Motors launched the Nano as the world's cheapest car " * 3}).json()
    assert d["chars"] > 100 and fac.get(f"/api/subjects/{sid}/pack").json()[0]["title"] == "Nano case"
    assert fac.get(f"/api/pack/{d['id']}").json()["text"].startswith("Tata Motors")
    assert fac.post(f"/api/subjects/{sid}/pack", json={"title": "x", "kind": "case", "text": "too short"}).status_code == 422
    assert fac2.delete(f"/api/pack/{d['id']}").status_code == 403
    from app.assessment.blueprint import pack_for_generation
    with Session(get_engine()) as db:
        assert pack_for_generation(db, sid, ["Pricing strategies"])[0]["title"] == "Nano case"
    assert fac.delete(f"/api/pack/{d['id']}").status_code == 200


# ---------------- C2: gold set, gate, item analysis ----------------
from app.assessment.gold import agreement, anchors_from, evaluate  # noqa: E402
from app.assessment.itemstats import judge, pearson  # noqa: E402
from app.assessment.scoring import quadratic_weighted_kappa  # noqa: E402


def test_qwk_and_agreement_pure():
    assert quadratic_weighted_kappa([0, 1, 2, 3, 4], [0, 1, 2, 3, 4], 5) == 1.0
    assert quadratic_weighted_kappa([0, 1, 2, 3, 4], [4, 3, 2, 1, 0], 5) < 0
    near = quadratic_weighted_kappa([0, 1, 2, 3, 4, 2], [0, 1, 3, 3, 4, 2], 5)
    far = quadratic_weighted_kappa([0, 1, 2, 3, 4, 2], [4, 1, 0, 3, 0, 2], 5)
    assert near > 0.9 and far < near  # big disagreements hurt more than near-misses
    assert quadratic_weighted_kappa([2, 2, 2], [2, 2, 2], 5) == 1.0 and quadratic_weighted_kappa([], [], 5) is None
    st = agreement([(10, 9, 10), (5, 5, 10), (0, 1, 10), (8, 8, 10)])
    assert st["n"] == 4 and st["mae_pct"] == pytest.approx(7.5 - 5, abs=2.6) and -10 < st["bias_pct"] < 10
    assert evaluate({"n": 3, "qwk": 0.9, "mae_pct": 2}, 6, 0.75, 10)[0] is False
    assert evaluate({"n": 8, "qwk": 0.6, "mae_pct": 2}, 6, 0.75, 10)[1].startswith("Agreement")
    assert evaluate({"n": 8, "qwk": 0.9, "mae_pct": 14}, 6, 0.75, 10)[1].startswith("Average error")
    assert evaluate({"n": 8, "qwk": 0.9, "mae_pct": 4}, 6, 0.75, 10)[0] is True


def test_anchor_selection_and_item_judgement_pure():
    items = [{"id": i, "question": f"Q{i}", "answer": f"A{i}", "percent": p} for i, p in enumerate([10, 30, 50, 60, 70, 80, 95])]
    a = anchors_from(items)
    assert [x["percent"] for x in a] == [10, 60, 95]                      # lowest, middle, highest
    assert anchors_from(items[:4]) == []                                  # too few examples to calibrate on
    assert [x["percent"] for x in anchors_from(items, exclude_id=0)] == [30, 70, 95]  # never anchors on the answer being graded
    assert pearson([1, 0, 1, 0], [1, 0, 1, 0]) == 1.0 and pearson([1, 1, 1], [1, 2, 3]) is None
    flags, pull = judge({"n": 30, "difficulty": 0.5, "discrimination": -0.4, "reports": 0, "dead_distractors": ["C"]}, 10)
    assert pull and any("Negative discrimination" in f for f in flags) and any("Distractor C" in f for f in flags)
    flags, pull = judge({"n": 4, "difficulty": 1.0, "discrimination": None, "reports": 0, "dead_distractors": []}, 10)
    assert flags == [] and not pull                                       # too few attempts to judge
    assert judge({"n": 12, "difficulty": 0.99, "discrimination": 0.4, "reports": 0, "dead_distractors": []}, 10)[0][0].startswith("Too easy")
    assert judge({"n": 3, "difficulty": 0.5, "discrimination": None, "reports": 3, "dead_distractors": []}, 10)[1] is True


GOLD_Q = {"prompt": "Explain how segmentation improves targeting.", "marks": 10, "answer_key": "Key points: bases, fit, targeting.",
          "rubric": [{"criterion": "Accuracy", "max_marks": 5, "descriptor": "correct"}, {"criterion": "Application", "max_marks": 5, "descriptor": "applied"}]}


def test_gold_gate_flow(faculty_subject, monkeypatch):
    sid, fac, fac2, s1, admin = faculty_subject
    lengths = [30, 90, 150, 210, 270, 330, 60, 240]
    # faculty marks agree with a grader that scores by length (the fake provider's behaviour)
    for ln in lengths:
        r = fac.post(f"/api/subjects/{sid}/gold", json={"type_key": "short_answer", "payload": GOLD_Q, "answer_text": "w" * ln, "faculty_score": round(10 * min(1, ln / 300), 2)})
        assert r.status_code == 201, r.text
    assert fac.post(f"/api/subjects/{sid}/gold", json={"type_key": "mcq", "payload": GOLD_Q, "answer_text": "w" * 30, "faculty_score": 5}).status_code == 400
    assert fac.post(f"/api/subjects/{sid}/gold", json={"type_key": "short_answer", "payload": GOLD_Q, "answer_text": "w" * 30, "faculty_score": 11}).status_code == 422
    assert fac.post(f"/api/subjects/{sid}/gold", json={"type_key": "short_answer", "payload": {**GOLD_Q, "rubric": []}, "answer_text": "w" * 30, "faculty_score": 5}).status_code == 422
    assert all("ai_score" not in g for g in fac.get(f"/api/subjects/{sid}/gold?type_key=short_answer").json())
    st = fac.get(f"/api/subjects/{sid}/gold/status").json()
    sa = next(t for t in st["types"] if t["type_key"] == "short_answer")
    assert sa["gold_items"] == 8 and not sa["cleared"] and all(t["type_key"] != "mcq" for t in st["types"])

    # gate is admin-only and blocks publishing until the grader has been validated
    assert fac.put(f"/api/subjects/{sid}/gate/short_answer", json={"required": True}).status_code == 403
    assert admin.put(f"/api/subjects/{sid}/gate/short_answer", json={"required": True}).status_code == 200
    now = utcnow()
    body = {"subject_id": sid, "title": "Gated", "opens_at": (now - timedelta(hours=1)).isoformat(), "closes_at": (now + timedelta(hours=2)).isoformat(), "duration_min": 30,
            "total_marks": 20, "difficulty": "medium", "num_questions": 2, "allowed_types": ["short_answer"], "defence_weight_pct": 0, "defence_items": 0}
    sch = fac.post("/api/schedules", json=body).json()
    r = fac.post(f"/api/schedules/{sch['id']}/publish")
    assert r.status_code == 409 and "not cleared" in r.json()["detail"]

    rid = fac.post(f"/api/subjects/{sid}/gold/run", json={"type_key": "short_answer"}).json()["run_id"]
    run = None
    t0 = time.time()
    while time.time() - t0 < 30:
        run = fac.get(f"/api/gold/runs/{rid}").json()
        if run["status"] != "running":
            break
        time.sleep(0.2)
    assert run["status"] == "done" and run["n"] == 8 and run["qwk"] >= 0.75 and run["mae_pct"] <= 10 and run["passed"], run
    assert len(run["details"]) == 8 and run["prompt_version"] == "v3"
    assert next(x for x in fac.get(f"/api/subjects/{sid}/gold/status").json()["types"] if x["type_key"] == "short_answer")["cleared"] is True
    assert fac.post(f"/api/schedules/{sch['id']}/publish").status_code == 200

    # a changed grading model invalidates the clearance: start is refused, publish of another test too
    import app.assessment.gold as gold
    monkeypatch.setattr(gold, "configured_grade_model", lambda: "some-other-model")
    c = fac.get(f"/api/subjects/{sid}/gold/status").json()["types"]
    assert not next(t for t in c if t["type_key"] == "short_answer")["cleared"] and "changed" in next(t for t in c if t["type_key"] == "short_answer")["reason"]
    r = s1.post(f"/api/tests/{sch['id']}/start", json={"type_key": "short_answer"})
    assert r.status_code == 409 and "unavailable" in r.json()["detail"]
    monkeypatch.undo()

    # disagreeing faculty marks fail the gate
    fac2_gold = fac.get(f"/api/subjects/{sid}/gold?type_key=short_answer").json()
    for g in fac2_gold:
        fac.delete(f"/api/gold/{g['id']}")
    for ln in lengths:
        fac.post(f"/api/subjects/{sid}/gold", json={"type_key": "short_answer", "payload": GOLD_Q, "answer_text": "w" * ln, "faculty_score": round(10 * (1 - min(1, ln / 300)), 2)})
    rid = fac.post(f"/api/subjects/{sid}/gold/run", json={"type_key": "short_answer"}).json()["run_id"]
    t0 = time.time()
    while time.time() - t0 < 30 and fac.get(f"/api/gold/runs/{rid}").json()["status"] == "running":
        time.sleep(0.2)
    bad = fac.get(f"/api/gold/runs/{rid}").json()
    assert not bad["passed"] and bad["qwk"] < 0.75
    assert not next(t for t in fac.get(f"/api/subjects/{sid}/gold/status").json()["types"] if t["type_key"] == "short_answer")["cleared"]
    assert fac2.get(f"/api/subjects/{sid}/gold/status").status_code == 403
    admin.put(f"/api/subjects/{sid}/gate/short_answer", json={"required": False})  # leave the shared world ungated
    fac.post(f"/api/schedules/{sch['id']}/cancel")


def test_blind_candidates_and_from_question(faculty_subject):
    sid, fac, fac2, s1, admin = faculty_subject
    from test_phase_b import take
    take(s1, sid, "z" * 300)  # a graded short_answer attempt exists
    cands = fac.get(f"/api/subjects/{sid}/gold/candidates?type_key=short_answer&n=3").json()
    assert cands and all("grade" not in c and "student" not in c and "score" not in str(c.keys()) for c in cands)
    c = cands[0]
    ok = fac.post(f"/api/subjects/{sid}/gold/from-question", json={"question_id": c["question_id"], "faculty_score": c["marks"] / 2})
    assert ok.status_code == 201 and ok.json()["faculty_score"] == c["marks"] / 2
    assert fac.post(f"/api/subjects/{sid}/gold/from-question", json={"question_id": c["question_id"], "faculty_score": 1}).status_code == 409
    assert fac.post(f"/api/subjects/{sid}/gold/from-question", json={"question_id": c["question_id"], "faculty_score": 9999}).status_code in (409, 422)
    assert all(x["question_id"] != c["question_id"] for x in fac.get(f"/api/subjects/{sid}/gold/candidates?type_key=short_answer&n=10").json())
    # the grader audit counts overrides and their direction
    aud = fac.get(f"/api/subjects/{sid}/grader-audit").json()
    assert aud and aud[0]["graded"] >= 1 and "override_rate" in aud[0]


def test_item_analysis_flags_and_pulls_bad_items(faculty_subject):
    from fastapi.testclient import TestClient
    from app.main import app
    sid, fac, fac2, s1, admin = faculty_subject

    def mc(prompt, correct):
        return {"prompt": prompt, "marks": 1, "topic": "Pricing strategies", "options": [{"id": k, "text": f"opt {k}"} for k in "ABCD"], "correct_option": correct,
                "answer_key": "x", "explanation": "e", "option_feedback": {"B": "Confuses cost-plus with value-based pricing"}}
    ids = {}
    for name in ("alpha", "beta"):
        it = fac.post("/api/bank", json={"subject_id": sid, "type_key": "mcq", "difficulty": "medium", "payload": mc(f"Item {name}?", "A")}).json()
        assert fac.post(f"/api/bank/{it['id']}/approve").status_code == 200
        ids[name] = it["id"]
    assert fac.put(f"/api/subjects/{sid}/policies/mcq", json={"bank_pct": 100}).status_code == 200
    studs = []
    for i in range(8):
        c = TestClient(app)
        c.__enter__()
        assert c.post("/api/auth/register", json={"email": f"item{i}@uni.edu", "name": f"Item S{i}", "password": "StudentPass1!", "programme": "MBA", "year": 1}).status_code == 200
        studs.append(c)
    qids = {}
    for i, c in enumerate(studs):
        aid = c.post("/api/assessments", json={"subject_id": sid, "type_key": "mcq", "difficulty": "medium", "num_questions": 2}).json()["id"]
        a = wait_for(c, f"/api/assessments/{aid}", ("ready",))
        assert len(a["questions"]) == 2
        ans = {}
        for q in a["questions"]:
            alpha = "alpha" in q["prompt"]
            # first half get alpha right and beta wrong; second half the reverse -> alpha is negatively discriminating
            good = (i < 4) if alpha else (i >= 4)
            ans[q["id"]] = {"choice": "A" if good else "B"}
            if alpha:
                qids[i] = q["id"]
        c.put(f"/api/assessments/{aid}/answers", json={"answers": ans})
        c.post(f"/api/assessments/{aid}/submit")
        wait_for(c, f"/api/assessments/{aid}", ("graded",))
    res = fac.post(f"/api/subjects/{sid}/item-analysis").json()
    a_row = next(r for r in res["items"] if r["item_id"] == ids["alpha"])
    assert a_row["n"] == 8 and a_row["difficulty"] == 0.5 and a_row["discrimination"] < -0.9
    assert any("Negative discrimination" in f for f in a_row["flags"]) and a_row["status"] == "approved"  # not applied yet, and n < 20 so not pulled by statistics alone
    # three student reports on the same item pull it from circulation
    for i in (0, 1, 2):
        assert studs[i].post(f"/api/questions/{qids[i]}/report", json={"reason": "The key looks wrong to me"}).status_code == 200
    res = fac.post(f"/api/subjects/{sid}/item-analysis?apply=true").json()
    a_row = next(r for r in res["items"] if r["item_id"] == ids["alpha"])
    assert a_row["pulled"] and a_row["status"] == "review" and any("reported a problem" in f for f in a_row["flags"])
    listed = {i["id"]: i for i in fac.get(f"/api/bank?subject_id={sid}&type_key=mcq").json()}
    assert listed[ids["alpha"]]["status"] == "review" and listed[ids["alpha"]]["flags"] and listed[ids["beta"]]["status"] == "approved"
    # a pulled item is no longer drawn into new tests
    c = TestClient(app)
    c.__enter__()
    c.post("/api/auth/register", json={"email": "item99@uni.edu", "name": "Late", "password": "StudentPass1!", "programme": "MBA", "year": 1})
    aid = c.post("/api/assessments", json={"subject_id": sid, "type_key": "mcq", "difficulty": "medium", "num_questions": 2}).json()["id"]
    a = wait_for(c, f"/api/assessments/{aid}", ("ready",))
    assert not any("alpha" in q["prompt"] for q in a["questions"])
    assert fac2.post(f"/api/subjects/{sid}/item-analysis").status_code == 403
    fac.put(f"/api/subjects/{sid}/policies/mcq", json={"bank_pct": 0})


# ---------------- C3: oral queue, supervised anchor, appeals ----------------
from fastapi.testclient import TestClient  # noqa: E402

from app.assessment.review import sampled  # noqa: E402
from app.main import app  # noqa: E402


def new_student(email, name="Phase C Student"):
    c = TestClient(app)
    c.__enter__()
    r = c.post("/api/auth/register", json={"email": email, "name": name, "password": "StudentPass1!", "programme": "MBA", "year": 1})
    assert r.status_code == 200, r.text
    return c, r.json()


def sched(fac, sid, title, **kw):
    now = utcnow()
    body = {"subject_id": sid, "title": title, "opens_at": (now - timedelta(hours=1)).isoformat(), "closes_at": (now + timedelta(hours=2)).isoformat(), "duration_min": 30,
            "total_marks": 20, "difficulty": "medium", "num_questions": 2, "allowed_types": ["short_answer"], "defence_weight_pct": 0, "defence_items": 0, **kw}
    r = fac.post("/api/schedules", json=body)
    assert r.status_code == 201, r.text
    s = r.json()
    assert fac.post(f"/api/schedules/{s['id']}/publish").status_code == 200
    return s


def sit(c, schedule_id, text, code=""):
    r = c.post(f"/api/tests/{schedule_id}/start", json={"type_key": "short_answer", "access_code": code})
    assert r.status_code == 201, r.text
    aid = r.json()["assessment_id"]
    a = wait_for(c, f"/api/assessments/{aid}", ("ready",))
    c.put(f"/api/assessments/{aid}/answers", json={"answers": {q["id"]: {"text": text} for q in a["questions"]}})
    assert c.post(f"/api/assessments/{aid}/submit", json={"predicted_percent": 50}).status_code == 200
    wait_for(c, f"/api/assessments/{aid}", ("graded",))
    return aid


def test_sampling_is_deterministic_and_bounded():
    assert all(sampled(i, 100) for i in range(50)) and not any(sampled(i, 0) for i in range(50))
    assert [sampled(i, 10) for i in range(200)] == [sampled(i, 10) for i in range(200)]
    share = sum(sampled(i, 10) for i in range(2000)) / 2000
    assert 0.05 < share < 0.16  # about 10%


def test_supervised_session_oral_queue_and_anchor_gap(faculty_subject, monkeypatch):
    sid, fac, fac2, s1, admin = faculty_subject
    stu, me = new_student("anchor@uni.edu", "Anchor Student")
    sup = sched(fac, sid, "Invigilated anchor", supervised=True)
    code = sup["access_code"]
    assert len(code) == 6 and code.isdigit()
    mine = {t["id"]: t for t in stu.get("/api/tests").json()}
    assert mine[sup["id"]]["supervised"] is True and code not in str(mine[sup["id"]])  # students never see the code
    for bad in ("", "000000" if code != "000000" else "111111"):
        r = stu.post(f"/api/tests/{sup['id']}/start", json={"type_key": "short_answer", "access_code": bad})
        assert r.status_code == 403 and "invigilator" in r.json()["detail"]
    assert fac.post(f"/api/schedules/{sup['id']}/code").status_code == 200 and fac2.post(f"/api/schedules/{sup['id']}/code").status_code == 403
    code = fac.post(f"/api/schedules/{sup['id']}/code").json()["access_code"]

    monkeypatch.setattr("app.assessment.review.sampled", lambda aid, pct: True)  # force the random audit sample
    anchor_attempt = sit(stu, sup["id"], "short answer " * 3, code)             # weak result under supervision
    monkeypatch.undo()
    q = fac.get(f"/api/oral?subject_id={sid}&status=pending").json()
    row = next(x for x in q if x["assessment_id"] == anchor_attempt)
    assert "Random audit sample" in row["reasons"] and row["student"]["name"] == "Anchor Student"

    # strong unsupervised verified work -> large positive gap vs the anchor
    u1, u2 = sched(fac, sid, "Unsupervised A"), sched(fac, sid, "Unsupervised B")
    last = [sit(stu, u["id"], "x" * 400) for u in (u1, u2)][-1]
    res = fac.get(f"/api/anchor/{sid}").json()
    me_row = next(r for r in res["rows"] if r["student_id"] == me["id"])
    assert me_row["flag"] and me_row["gap"] >= res["threshold_pp"] and me_row["n_anchor"] == 1 and me_row["n_unsupervised"] == 2 and me_row["latest_unsupervised_id"] == last
    add = fac.post("/api/oral", json={"assessment_id": last, "reason": "Anchor gap: unsupervised results far above invigilated result"})
    assert add.status_code == 201 and any(x.startswith("Anchor gap") for x in add.json()["reasons"])  # joins any reasons already queued (process signals)
    assert fac.post("/api/oral", json={"assessment_id": last, "reason": "Second note"}).json()["id"] == add.json()["id"]  # one entry per attempt, reasons accumulate

    # completing a viva
    oid = row["id"]
    assert fac.post(f"/api/oral/{oid}/complete", json={"outcome": "adjusted"}).status_code == 422
    assert fac.post(f"/api/oral/{oid}/complete", json={"outcome": "concern", "notes": "x"}).status_code == 422
    assert fac2.post(f"/api/oral/{oid}/complete", json={"outcome": "confirmed"}).status_code == 403
    assert stu.get("/api/oral").status_code == 403
    before = stu.get(f"/api/assessments/{anchor_attempt}/result").json()
    done = fac.post(f"/api/oral/{oid}/complete", json={"outcome": "adjusted", "adjusted_percent": 62.5, "notes": "Explained the working fluently in person."}).json()
    assert done["status"] == "done" and done["new_total"] == pytest.approx(before["max_total"] * 0.625, abs=0.01)
    after = stu.get(f"/api/assessments/{anchor_attempt}/result").json()
    assert after["total"] == done["new_total"] and after["total"] > before["total"] and after["oral"]["outcome"] == "adjusted" and "notes" not in after["oral"]
    assert after["report"]["oral_adjustment"]["from"] == before["total"]
    assert "Explained" in fac.get(f"/api/faculty/attempts/{anchor_attempt}").json()["oral"]["notes"]
    assert fac.post(f"/api/oral/{oid}/complete", json={"outcome": "confirmed"}).status_code == 409


def test_appeals_flow(faculty_subject):
    sid, fac, fac2, s1, admin = faculty_subject
    from test_phase_b import take
    stu, me = new_student("appeal@uni.edu", "Appealing Student")
    other, _ = new_student("appeal2@uni.edu", "Someone Else")
    aid = take(stu, sid, "brief answer " * 4)
    res = stu.get(f"/api/assessments/{aid}/result").json()
    q = res["questions"][0]
    mx = q["marks"]
    assert stu.post(f"/api/assessments/{aid}/appeals", json={"question_id": q["id"], "reason": "unfair"}).status_code == 422
    assert other.post(f"/api/assessments/{aid}/appeals", json={"question_id": q["id"], "reason": "This is not my attempt at all"}).status_code == 404
    ap = stu.post(f"/api/assessments/{aid}/appeals", json={"question_id": q["id"], "reason": "My answer covers the key points but was marked as missing them."})
    assert ap.status_code == 201 and ap.json()["old_score"] == q["grade"]["score"]
    assert stu.post(f"/api/assessments/{aid}/appeals", json={"question_id": q["id"], "reason": "Second attempt at the same appeal text"}).status_code == 409
    apid = ap.json()["id"]
    staff_list = fac.get(f"/api/appeals?subject_id={sid}&status=open").json()
    assert any(a["id"] == apid and a["student"]["name"] == "Appealing Student" for a in staff_list)
    assert other.get("/api/appeals").json() == [] and stu.get("/api/appeals").json()[0]["status"] == "open"
    audit = fac.get(f"/api/appeals/{apid}").json()["audit"]
    assert audit["grade"]["prompt_version"] == "v3" and audit["grade"]["model"] and audit["rubric"] and "text" in audit["answer"]
    assert fac2.get(f"/api/appeals/{apid}").status_code == 403 and stu.get(f"/api/appeals/{apid}").status_code == 403
    assert fac.post(f"/api/appeals/{apid}/decide", json={"decision": "upheld", "response": "You are right."}).status_code == 422  # needs a corrected mark
    assert fac.post(f"/api/appeals/{apid}/decide", json={"decision": "upheld", "response": "You are right.", "new_score": mx + 1}).status_code == 422
    dec = fac.post(f"/api/appeals/{apid}/decide", json={"decision": "upheld", "response": "On re-reading, the key points are covered.", "new_score": mx})
    assert dec.status_code == 200 and dec.json()["status"] == "upheld" and dec.json()["new_score"] == mx
    after = stu.get(f"/api/assessments/{aid}/result").json()
    g = after["questions"][0]["grade"]
    assert g["score"] == mx and g["override_score"] == mx and after["total"] > res["total"] and g["override_comment"].startswith("Appeal:")
    mine = stu.get("/api/appeals").json()[0]
    assert mine["status"] == "upheld" and "key points" in mine["response"]
    assert fac.post(f"/api/appeals/{apid}/decide", json={"decision": "rejected", "response": "Changed my mind."}).status_code == 409
    # whole-result appeal: decided with a response only; rejected appeals change nothing
    whole = stu.post(f"/api/assessments/{aid}/appeals", json={"reason": "I think the overall band is too low given my effort."}).json()
    rej = fac.post(f"/api/appeals/{whole['id']}/decide", json={"decision": "rejected", "response": "The marks follow the rubric."})
    assert rej.status_code == 200 and stu.get(f"/api/assessments/{aid}/result").json()["total"] == after["total"]
    # the appeal window closes
    with Session(get_engine()) as db:
        from app.models import Grade
        from app.models import Question as Q
        for gr in db.exec(select(Grade).join(Q, Grade.question_id == Q.id).where(Q.assessment_id == aid)).all():
            gr.graded_at = utcnow() - timedelta(days=30)
            db.add(gr)
        db.commit()
    late = stu.post(f"/api/assessments/{aid}/appeals", json={"question_id": res["questions"][1]["id"], "reason": "I would like this one looked at as well, please."})
    assert late.status_code == 409 and "closed" in late.json()["detail"]
