"""Tests that run without API keys or network."""

import json
import os

os.environ["MOCK_LLM"] = "1"

import agent  # noqa: E402  (after MOCK_LLM is set)


def test_mock_policy_calls_tools_then_answers_json():
    state = {"iid": 223, "step": 0}

    _, calls, _ = agent.mock_step([], state)
    assert calls[0]["name"] == "fetch_issue"

    state["title"] = "Collector ignores maxBytes"
    _, calls, _ = agent.mock_step([], state)
    assert calls[0]["name"] == "list_labels"

    _, calls, _ = agent.mock_step([], state)
    assert calls[0]["name"] == "search_issues"
    assert "#223" in calls[0]["arguments"]["query"]

    content, calls, _ = agent.mock_step([], state)
    assert calls == []
    assert json.loads(content)["priority"] == "P2"


def test_execute_tool_returns_error_instead_of_raising(monkeypatch):
    def boom():
        raise ValueError("kaboom")

    monkeypatch.setitem(agent.TOOLS, "boom", boom)
    out = agent.execute_tool("boom", {})
    assert out["ok"] is False
    assert "kaboom" in out["error"]


def test_execute_tool_wraps_success(monkeypatch):
    monkeypatch.setitem(agent.TOOLS, "echo", lambda x: {"x": x})
    out = agent.execute_tool("echo", {"x": 1})
    assert out == {"ok": True, "result": {"x": 1}}
