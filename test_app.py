"""API tests for the web app (no keys, no network)."""

import os

os.environ.setdefault("MOCK_LLM", "1")

from fastapi.testclient import TestClient  # noqa: E402

import app  # noqa: E402
from app import app as fastapi_app  # noqa: E402

client = TestClient(fastapi_app)


def test_index_serves_html():
    r = client.get("/")
    assert r.status_code == 200
    assert "Issue Triage Copilot" in r.text


def test_healthz():
    assert client.get("/healthz").json() == {"ok": True}


def test_triage_endpoint_wraps_agent_result(monkeypatch):
    fake = {
        "final": "{}",
        "triage": {"summary": "s", "labels": ["bug"], "priority": "P2"},
        "steps": [{"type": "tool", "name": "fetch_issue", "ms": 3, "ok": True}],
        "tokens": {"prompt": 0, "completion": 0},
        "issue": {"iid": 223, "title": "t", "url": "u"},
        "mock": True,
    }
    monkeypatch.setattr(app.agent, "run_agent", lambda iid: fake)
    r = client.get("/api/triage/223")
    assert r.status_code == 200
    body = r.json()
    assert body["issue"]["iid"] == 223
    assert body["triage"]["priority"] == "P2"


def test_triage_endpoint_reports_agent_errors(monkeypatch):
    def boom(iid):
        raise RuntimeError("gitlab down")

    monkeypatch.setattr(app.agent, "run_agent", boom)
    r = client.get("/api/triage/1")
    assert r.status_code == 502
    assert "gitlab down" in r.json()["detail"]
