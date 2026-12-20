"""Issue triage agent, traced with Sentry Agent Tracing.

Span structure for one issue:

    invoke_agent Issue Triage Agent          (gen_ai.invoke_agent)
      |- execute_tool fetch_issue            (gen_ai.execute_tool)
      |- execute_tool search_issues          (gen_ai.execute_tool)
      `- chat <model>                        (gen_ai.chat, auto-instrumented)

The model call is instrumented automatically by the Sentry OpenAI
integration. The agent and tool spans are manual, following
https://docs.sentry.io/platforms/python/agent-tracing/manual-instrumentation/

Run:
    python agent.py 223 213 261

Reproduce the bug from the blog post:
    $env:BROKEN_SEARCH="1"; python agent.py 223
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
# The GitLab tool calls are still real; only the model answer is canned.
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


def _tool_span(name: str, description: str, arguments: dict):
    """Create a gen_ai.execute_tool span with the attributes Sentry expects."""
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


def fetch_issue(iid: int) -> dict:
    """Tool 1: read one issue from GitLab's public API."""
    with _tool_span("fetch_issue", "Read one issue from GitLab", {"iid": iid}) as span:
        try:
            r = requests.get(
                f"{GITLAB_API}/projects/{PROJECT_ID}/issues/{iid}", timeout=30
            )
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
    """Tool 2: find issues with a similar title.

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
                url = f"{GITLAB_API}/projects/{PROJECT_ID}/issues?search={query}&per_page=5"
                r = requests.get(url, timeout=30)
            else:
                r = requests.get(
                    f"{GITLAB_API}/projects/{PROJECT_ID}/issues",
                    params={"search": query, "per_page": 5},
                    timeout=30,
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


def call_model(prompt: str) -> tuple[str, int, int]:
    """Ask the LLM. Returns (answer, prompt_tokens, completion_tokens)."""
    if MOCK_LLM:
        return (
            "[mock] Summary: dry run without an LLM key.\n"
            "Labels: collector, config, bug\n"
            "Priority: P2 (placeholder - run with a real key for a real answer)",
            0,
            0,
        )
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
    )
    return (
        resp.choices[0].message.content,
        resp.usage.prompt_tokens,
        resp.usage.completion_tokens,
    )


def triage(iid: int) -> str:
    """One agent run: invoke_agent -> tools -> model -> final answer."""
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

        issue = fetch_issue(iid)
        similar = search_issues(f"{issue['title']} #{iid}")

        prompt = (
            "You are triaging a GitLab issue. Reply with:\n"
            "1. a one-line summary\n"
            "2. three suggested labels\n"
            "3. a priority (P1/P2/P3) with one reason\n\n"
            f"Issue #{issue['iid']}: {issue['title']}\n"
            f"State: {issue['state']} | Labels: {issue['labels']}\n\n"
            f"{issue['body']}\n\n"
            f"Similar issues found: {similar}"
        )

        answer, prompt_tokens, completion_tokens = call_model(prompt)

        agent_span.set_attribute(
            "gen_ai.output.messages",
            json.dumps(
                [{"role": "assistant", "parts": [{"type": "text", "content": answer}]}]
            ),
        )

        print(f"\n--- issue #{iid} ---")
        print(answer)
        print(f"[tokens] prompt={prompt_tokens} completion={completion_tokens}")
        return answer


if __name__ == "__main__":
    iids = [int(a) for a in sys.argv[1:]] or [223, 213, 261]
    for iid in iids:
        started = time.time()
        try:
            triage(iid)
        except Exception as exc:  # noqa: BLE001
            sentry_sdk.capture_exception(exc)
            print(f"\n--- issue #{iid} FAILED: {exc}")
        print(f"[latency] issue #{iid} took {time.time() - started:.1f}s")
