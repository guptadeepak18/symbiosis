import os
import tempfile
import time

import pytest

_tmp = tempfile.mkdtemp(prefix="symbiosis-test-")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "AI_PROVIDER": "fake",
    "AI_FALLBACK_PROVIDER": "",
    "SECRET_KEY": "test-secret-key-test-secret-key-123",
    "ADMIN_EMAIL": "admin@uni.edu",
    "ADMIN_PASSWORD": "AdminPass123!",
    "DAILY_GENERATION_CAP": "50",
    "GOLD_MIN_ITEMS": "6",
    "ITEM_MIN_ATTEMPTS": "6",
})

from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email, password):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def new_client():
    return TestClient(app)


@pytest.fixture(scope="session")
def world(client):
    """admin + faculty + 2 students + one subject with syllabus."""
    admin = TestClient(app)
    admin.__enter__()
    login(admin, "admin@uni.edu", "AdminPass123!")
    r = admin.post("/api/subjects", json={"code": "MKT101", "name": "Marketing Management", "programme": None, "year": 1})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    r = admin.put(f"/api/subjects/{sid}/syllabus", json={
        "syllabus_text": "Unit 1: STP. Unit 2: Pricing.",
        "topics": [{"unit_no": 1, "title": "Segmentation, Targeting, Positioning", "content": "STP"},
                   {"unit_no": 2, "title": "Pricing strategies", "content": "Cost-plus, value-based"}]})
    assert r.status_code == 200, r.text
    f = admin.post("/api/admin/users", json={"email": "fac@uni.edu", "name": "Prof Rao", "password": "FacultyPass1!", "role": "faculty"}).json()
    other = admin.post("/api/admin/users", json={"email": "fac2@uni.edu", "name": "Prof Other", "password": "FacultyPass1!", "role": "faculty"}).json()
    admin.post(f"/api/subjects/{sid}/faculty", json={"faculty_id": f["id"]})
    studs = []
    for i in (1, 2):
        c = TestClient(app)
        c.__enter__()
        r = c.post("/api/auth/register", json={"email": f"s{i}@uni.edu", "name": f"Student {i}", "password": "StudentPass1!", "programme": "MBA", "year": 1})
        assert r.status_code == 200, r.text
        studs.append(c)
    fac = TestClient(app)
    fac.__enter__()
    login(fac, "fac@uni.edu", "FacultyPass1!")
    fac2 = TestClient(app)
    fac2.__enter__()
    login(fac2, "fac2@uni.edu", "FacultyPass1!")
    return {"admin": admin, "fac": fac, "fac2": fac2, "s1": studs[0], "s2": studs[1], "sid": sid, "fac_id": f["id"], "other_id": other["id"]}


def wait_for(client, url, statuses, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(url)
        assert r.status_code == 200, r.text
        if r.json()["status"] in statuses:
            return r.json()
        time.sleep(0.1)
    raise AssertionError(f"timeout waiting for {statuses}: {r.json()['status']}")
