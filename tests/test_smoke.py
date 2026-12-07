from fastapi.testclient import TestClient

from main import app
from seed import seed


def test_health():
    with TestClient(app, headers={"X-Reviewer": "tester"}) as client:
        r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok", "queue_depth": 0}


def test_funds_after_seed():
    seed()
    with TestClient(app, headers={"X-Reviewer": "tester"}) as client:
        r = client.get("/funds")
    assert r.status_code == 200
    assert len(r.json()) >= 1
