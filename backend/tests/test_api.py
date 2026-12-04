"""HTTP-level tests through FastAPI's TestClient (runs the real lifespan: DB pool, Redis,
context load, replay planner)."""

import os

import pytest
from fastapi.testclient import TestClient

from t2rtd.api import SUGGESTED_QUESTIONS


@pytest.fixture(scope="module")
def client():
    from t2rtd.config import get_settings

    os.environ["T2RTD_PLANNER"] = "replay"
    # Same Redis server as configured, but the isolated test DB 15.
    os.environ["T2RTD_REDIS_URL"] = get_settings().redis_url.rsplit("/", 1)[0] + "/15"
    get_settings.cache_clear()
    from t2rtd.api import app

    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def test_health(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["database"] and h["redis"]
    assert h["planner"]["mode"] == "replay"
    assert h["context_drift"]["stale"] is False


def test_conversation_lifecycle(client):
    cid = client.post("/api/conversations").json()["conversation_id"]
    r = client.post(f"/api/conversations/{cid}/turns", json={"question": SUGGESTED_QUESTIONS[0]})
    assert r.status_code == 200
    body = r.json()
    for key in ("status", "request_id", "message", "result", "presentation", "sql", "timing", "planner"):
        assert key in body
    assert body["planner"]["label"].startswith("Replay fixture")
    assert body["sql"]["params"] == [] and body["result"]["executed_at"]
    # Refresh recovery: the conversation can be re-read
    state = client.get(f"/api/conversations/{cid}").json()
    assert len(state["turns"]) == 1 and state["turns"][0]["turn_id"] == body["turn_id"]
    # Reset
    assert client.delete(f"/api/conversations/{cid}").status_code == 204
    assert client.get(f"/api/conversations/{cid}").status_code == 404


def test_unknown_conversation(client):
    r = client.post("/api/conversations/not-a-real-id/turns", json={"question": "hi"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "conversation_not_found"


def test_validation_errors(client):
    cid = client.post("/api/conversations").json()["conversation_id"]
    assert client.post(f"/api/conversations/{cid}/turns", json={"question": ""}).status_code == 422
    assert client.post(f"/api/conversations/{cid}/turns", json={"question": "x" * 2001}).status_code == 422
    assert client.post(f"/api/conversations/{cid}/turns", json={"question": "q", "inject_fault": "drop_db"}).status_code == 422


def test_replay_unknown_question_fails_loudly(client):
    cid = client.post("/api/conversations").json()["conversation_id"]
    body = client.post(f"/api/conversations/{cid}/turns", json={"question": "How many interns joined in 1997?"}).json()
    assert body["status"] == "error" and body["error"]["code"] == "planner_no_fixture"
    assert body["result"] is None and body["sql"] is None


def test_no_secrets_in_responses(client):
    cid = client.post("/api/conversations").json()["conversation_id"]
    text = client.post(f"/api/conversations/{cid}/turns", json={"question": SUGGESTED_QUESTIONS[3]}).text
    text += client.get("/api/health").text + client.get("/api/meta").text
    for secret in ("t2rtd_reader_dev", "t2rtd_admin_dev", "password", "sk-ant"):
        assert secret not in text
