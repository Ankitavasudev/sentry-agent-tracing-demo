"""Issue triage agent, traced with Sentry Agent Tracing.

The agent loop:
    invoke_agent Issue Triage Agent            (gen_ai.invoke_agent)
      |- chat <model>                          (gen_ai.chat, model decides a tool)
      |- execute_tool fetch_issue              (gen_ai.execute_tool)
      |- chat <model>                          (gen_ai.chat)
      |- execute_tool list_labels
      |- execute_tool search_issues
      `- chat <model>                          (final answer, JSON triage)

The model chooses the tools itself (OpenAI function calling); the tools are
read-only calls to GitLab's public API. Every model and tool call lands in
one Sentry trace with token usage and error status.

Run:
    python agent.py 223 213 261

Reproduce the bug from the blog post:
    $env:BROKEN_SEARCH="1"; python agent.py 223

Dry run without keys (real GitLab calls, canned model answers):
    $env:MOCK_LLM="1"; python agent.py 223
"""

import json
import os
import sys
import time
from urllib.parse import quote

import requests
import sentry_sdk
import sentry_sdk.ai
from dotenv import load_dotenv

load_dotenv()

AGENT_NAME = "Issue Triage Agent"
MAX_STEPS = 6

# ---------------------------------------------------------------------------
# Sentry: initialize once. Every span below lands in the same trace.
# ---------------------------------------------------------------------------
sentry_sdk.init(
    dsn=os.environ.get("SENTRY_DSN"),
    traces_sample_rate=1.0,
    data_collection={"gen_ai": {"inputs": True, "outputs": True}},
)

# Import after Sentry init so the OpenAI client is auto-instrumented.
from openai import OpenAI  # noqa: E402

# MOCK_LLM=1 lets the agent run without any API key (dry run / CI).
# The GitLab tool calls are still real; only the model answers are canned.
MOCK_LLM = os.environ.get("MOCK_LLM") == "1"

client = None
if not MOCK_LLM:
    client = OpenAI(
        api_key=os.environ.get("LLM_API_KEY"),
        base_url=os.environ.get("LLM_BASE_URL") or None,
    )
MODEL = os.environ.get("LLM_MODEL", "llama-3.3-70b-versatile")

GITLAB_API = "https://gitlab.com/api/v4"
PROJECT = os.environ.get(
    "GITLAB_PROJECT", "gitlab-org/analytics-section/platform-insights/core"
)
PROJECT_ID = quote(PROJECT, safe="")

SYSTEM_PROMPT = (
    "You are an issue triage agent for a GitLab project. Use the available "
    "tools to gather context, then answer with strict JSON only: "
    '{"summary": "...", "labels": ["...", "...", "..."], '
    '"priority": "P1|P2|P3", "reason": "..."}'
)

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "fetch_issue",
            "description": "Read one issue (title, state, labels, body) from GitLab.",
            "parameters": {
                "type": "object",
                "properties": {"iid": {"type": "integer"}},
                "required": ["iid"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_issues",
            "description": "Search issues by text and return the best matches.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_labels",
            "description": "List the labels that exist in the project.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


# ---------------------------------------------------------------------------
# Tool spans
# ---------------------------------------------------------------------------
def _tool_span(name: str, description: str, arguments: dict):
    return sentry_sdk.start_span(
        name=f"execute_tool {name}",
        attributes={
            "sentry.op": "gen_ai.execute_tool",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.tool.name": name,
            "gen_ai.tool.description": description,
            "gen_ai.tool.call.arguments": json.dumps(arguments),
        },
    )


def _fail(span, exc: Exception) -> None:
    span.status = "error"
    span.set_attribute("error.type", type(exc).__name__)
    span.set_attribute("sentry.status.message", repr(exc))


def _get(path: str, params: dict | None = None, retries: int = 2) -> requests.Response:
    """GET with a small retry for transient GitLab errors."""
    last = None
    for attempt in range(retries + 1):
        r = requests.get(f"{GITLAB_API}{path}", params=params, timeout=30)
        if r.status_code < 500 and r.status_code != 429:
            return r
        last = r
        time.sleep(1 + attempt)
    return last


def fetch_issue(iid: int) -> dict:
    """Tool: read one issue from GitLab's public API."""
    with _tool_span("fetch_issue", "Read one issue from GitLab", {"iid": iid}) as span:
        try:
            r = _get(f"/projects/{PROJECT_ID}/issues/{iid}")
            r.raise_for_status()
            j = r.json()
            issue = {
                "iid": j["iid"],
                "title": j["title"],
                "state": j["state"],
                "labels": j["labels"],
                "body": (j.get("description") or "")[:1500],
            }
            span.set_attribute(
                "gen_ai.tool.call.result",
                json.dumps(
                    {"iid": issue["iid"], "title": issue["title"], "state": issue["state"]}
                ),
            )
            return issue
        except Exception as exc:  # noqa: BLE001
            _fail(span, exc)
            raise


def search_issues(query: str) -> list[dict]:
    """Tool: find issues with a similar title.

    BROKEN_SEARCH=1 reproduces the bug from the post: the query is pasted
    straight into the URL. A '#' in the query starts a URL fragment, so
    GitLab only receives the text before it and the search silently
    returns the wrong results. The fix is to pass the query via params.
    """
    with _tool_span(
        "search_issues", "Search GitLab issues by text", {"query": query}
    ) as span:
        try:
            if os.environ.get("BROKEN_SEARCH") == "1":
                # BUG: no URL encoding, the query is pasted into the URL
                r = requests.get(
                    f"{GITLAB_API}/projects/{PROJECT_ID}/issues?search={query}&per_page=5",
                    timeout=30,
                )
            else:
                r = _get(
                    f"/projects/{PROJECT_ID}/issues",
                    params={"search": query, "per_page": 5},
                )
            r.raise_for_status()
            results = [
                {"iid": x["iid"], "title": x["title"], "state": x["state"]}
                for x in r.json()
            ]
            span.set_attribute(
                "gen_ai.tool.call.result",
                json.dumps({"count": len(results), "iids": [x["iid"] for x in results]}),
            )
            return results
        except Exception as exc:  # noqa: BLE001
            _fail(span, exc)
            raise


def list_labels() -> list[str]:
    """Tool: list the labels that exist in the project."""
    with _tool_span("list_labels", "List project labels", {}) as span:
        try:
            r = _get(f"/projects/{PROJECT_ID}/labels", params={"per_page": 100})
            r.raise_for_status()
            names = [x["name"] for x in r.json()]
            span.set_attribute(
                "gen_ai.tool.call.result", json.dumps({"count": len(names)})
            )
            return names
        except Exception as exc:  # noqa: BLE001
            _fail(span, exc)
            raise


TOOLS = {
    "fetch_issue": fetch_issue,
    "search_issues": search_issues,
    "list_labels": list_labels,
}


def execute_tool(name: str, arguments: dict) -> dict:
    """Run a tool and turn its output/error into JSON for the model."""
    try:
        result = TOOLS[name](**arguments)
        return {"ok": True, "result": result}
    except Exception as exc:  # noqa: BLE001
        # A failed tool does not kill the run; the model sees the error
        # and can decide what to do next. Sentry marks the span as error.
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# Model calls
# ---------------------------------------------------------------------------
def call_model(messages: list, state: dict):
    """One model step. Returns (content, tool_calls, usage) where tool_calls
    is a list of {"id", "name", "arguments"} dicts."""
    if MOCK_LLM:
        return mock_step(messages, state)

    resp = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        tools=TOOL_DEFINITIONS,
        tool_choice="auto",
        temperature=0.2,
    )
    msg = resp.choices[0].message
    calls = []
    for tc in msg.tool_calls or []:
        try:
            args = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {}
        calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
    return msg.content, calls, resp.usage


def mock_step(messages: list, state: dict):
    """Scripted stand-in for the model so the loop runs without a key."""
    step = state.get("step", 0)
    state["step"] = step + 1
    if step == 0:
        calls = [{"id": "mock_1", "name": "fetch_issue", "arguments": {"iid": state["iid"]}}]
    elif step == 1:
        calls = [{"id": "mock_2", "name": "list_labels", "arguments": {}}]
    elif step == 2:
        calls = [
            {
                "id": "mock_3",
                "name": "search_issues",
                "arguments": {"query": f"{state.get('title', '')} #{state['iid']}"},
            }
        ]
    else:
        content = json.dumps(
            {
                "summary": f"[mock] {state.get('title', 'issue')} (#{state['iid']})",
                "labels": ["bug", "collector", "config"],
                "priority": "P2",
                "reason": "[mock] dry run without an LLM key",
            },
            indent=2,
        )
        return content, [], type("Usage", (), {"prompt_tokens": 0, "completion_tokens": 0})()

    class _Usage:
        prompt_tokens = 0
        completion_tokens = 0

    return None, calls, _Usage()


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------
def run_agent(iid: int, on_step=None) -> dict:
    """invoke_agent -> (chat -> tool)* -> final JSON answer.

    Returns the final answer, parsed triage, the step timeline, token usage
    and basic issue info. ``on_step(step)`` is called for every model/tool
    step (used by the CLI and the web UI).
    """
    steps: list[dict] = []

    def emit(step: dict) -> None:
        steps.append(step)
        if on_step:
            on_step(step)

    input_messages = [
        {
            "role": "user",
            "parts": [{"type": "text", "content": f"Triage issue #{iid}"}],
        }
    ]
    with sentry_sdk.start_span(
        name=f"invoke_agent {AGENT_NAME}",
        attributes={
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.input.messages": json.dumps(input_messages),
        },
    ) as agent_span:
        # Groups every AI span of this issue into one Conversation.
        sentry_sdk.ai.set_conversation_id(f"triage-issue-{iid}")

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Triage issue #{iid}. Fetch it first."},
        ]
        state = {"iid": iid, "step": 0}
        final = None
        prompt_tokens = completion_tokens = 0

        for _ in range(MAX_STEPS):
            started = time.perf_counter()
            content, calls, usage = call_model(messages, state)
            took = int((time.perf_counter() - started) * 1000)
            prompt_tokens += getattr(usage, "prompt_tokens", 0)
            completion_tokens += getattr(usage, "completion_tokens", 0)

            emit(
                {
                    "type": "model",
                    "name": "mock-model" if MOCK_LLM else MODEL,
                    "ms": took,
                    "summary": (content or "")[:140]
                    or f"{len(calls)} tool call(s) requested",
                }
            )

            if not calls:
                final = content
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": content,
                    "tool_calls": [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {
                                "name": c["name"],
                                "arguments": json.dumps(c["arguments"]),
                            },
                        }
                        for c in calls
                    ],
                }
            )
            for c in calls:
                started = time.perf_counter()
                result = execute_tool(c["name"], c["arguments"])
                took = int((time.perf_counter() - started) * 1000)

                if c["name"] == "fetch_issue" and result.get("ok"):
                    state["title"] = result["result"]["title"]
                    state["labels"] = result["result"].get("labels", [])
                    state["issue_state"] = result["result"].get("state")

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": c["id"],
                        "content": json.dumps(result)[:4000],
                    }
                )

                if result.get("ok"):
                    r = result["result"]
                    if isinstance(r, dict):
                        summary = f"#{r.get('iid')} {r.get('title', '')}".strip()
                    elif isinstance(r, list):
                        summary = f"{len(r)} result(s)"
                    else:
                        summary = str(r)[:120]
                else:
                    summary = result.get("error", "error")

                emit(
                    {
                        "type": "tool",
                        "name": c["name"],
                        "arguments": c["arguments"],
                        "ms": took,
                        "ok": bool(result.get("ok")),
                        "summary": str(summary)[:160],
                    }
                )

        if final is None:
            final = json.dumps({"error": "agent stopped after MAX_STEPS"})

        agent_span.set_attribute(
            "gen_ai.output.messages",
            json.dumps(
                [{"role": "assistant", "parts": [{"type": "text", "content": final}]}]
            ),
        )
        agent_span.set_attribute("gen_ai.usage.prompt_tokens", prompt_tokens)
        agent_span.set_attribute("gen_ai.usage.completion_tokens", completion_tokens)

        try:
            triage = json.loads(final)
        except (json.JSONDecodeError, TypeError):
            triage = None

        return {
            "final": final,
            "triage": triage,
            "steps": steps,
            "tokens": {"prompt": prompt_tokens, "completion": completion_tokens},
            "issue": {
                "iid": iid,
                "title": state.get("title", f"issue #{iid}"),
                "state": state.get("issue_state", ""),
                "labels": state.get("labels", []),
                "url": f"https://gitlab.com/{PROJECT}/-/work_items/{iid}",
            },
            "mock": MOCK_LLM,
        }


if __name__ == "__main__":
    iids = [int(a) for a in sys.argv[1:]] or [223, 213, 261]
    for iid in iids:
        started = time.time()
        try:
            res = run_agent(iid)
            print(f"\n--- issue #{iid} ---")
            if res["triage"]:
                print(json.dumps(res["triage"], indent=2))
            else:
                print(res["final"])
            print(
                f"[tokens] prompt={res['tokens']['prompt']} "
                f"completion={res['tokens']['completion']}"
            )
        except Exception as exc:  # noqa: BLE001
            sentry_sdk.capture_exception(exc)
            print(f"\n--- issue #{iid} FAILED: {exc}")
        print(f"[latency] issue #{iid} took {time.time() - started:.1f}s")
