# Issue triage agent - Sentry Agent Tracing Challenge

A small AI agent that triages GitLab issues. Two tool calls (fetch an issue,
search similar issues) and one model call per run, all traced with Sentry.

## Why this submission fits the judging criteria

- **Meaningful use of Sentry Agent Tracing**: proper `gen_ai.invoke_agent`
  span, `gen_ai.execute_tool` spans with arguments/results/error status, an
  auto-instrumented `gen_ai.chat` span with token usage, and a Conversation
  ID per issue.
- **Clearly explained traces**: the post walks through one real bug found in
  the trace (an unencoded search query) and compares the broken run with the
  fixed one.
- **Originality**: a beginner-friendly debugging story on a real public
  issue tracker, not a toy "hello world" agent.

## Span structure

```
invoke_agent Issue Triage Agent        (gen_ai.invoke_agent)
  |- execute_tool fetch_issue         (gen_ai.execute_tool)
  |- execute_tool search_issues       (gen_ai.execute_tool)
  `- chat <model>                     (gen_ai.chat, auto-instrumented)
```

## 1. Setup (10 minutes)

```powershell
cd C:\Users\ankit\sentry-agent-challenge
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 2. Accounts and keys (needed before running)

1. **Sentry** (free): https://sentry.io/signup/
   - Create a project -> choose **Python**
   - Copy the DSN into `.env` as `SENTRY_DSN`
2. **LLM key** (free options):
   - Groq: https://console.groq.com/keys (free tier)
   - or Gemini: https://aistudio.google.com/apikey (use the OpenAI-compatible URL from `.env.example`)
   - Put the key in `.env` as `LLM_API_KEY`

Copy `.env.example` to `.env` and fill it in:

```powershell
Copy-Item .env.example .env
```

### Dry run without any key

The GitLab tool calls are real even without keys; only the model answer is
canned when `MOCK_LLM=1`:

```powershell
$env:MOCK_LLM="1"
python agent.py 223
```

For the challenge submission, run it with a real Sentry DSN and LLM key.

## Web app (Issue Triage Copilot)

A small FastAPI app with a UI on top of the same agent:

```powershell
$env:MOCK_LLM="1"
.\.venv\Scripts\python -m uvicorn app:app --port 8765
```

Open http://127.0.0.1:8765, type an issue number (223, 213, 261) and watch
the agent timeline: every model step and tool call with its latency.

Tests (no keys, no network to the model):

```powershell
.\.venv\Scripts\python -m pytest -q
```

Deploy for a live demo (needed for hackathons): create a free Render web
service from this repo - `render.yaml` already has the build and start
commands. Add `SENTRY_DSN` / `LLM_API_KEY` in the Render dashboard if you
want real traces and answers.


## 3. Run it (this creates the traces)

```powershell
python agent.py 223 213 261
```

Open Sentry -> your project -> Traces. You should see one trace per issue:

- `invoke_agent Issue Triage Agent`
  - `execute_tool fetch_issue`
  - `execute_tool search_issues`
  - `chat <model>` with token usage

## 4. Reproduce the bug from the post

```powershell
$env:BROKEN_SEARCH="1"
python agent.py 223
```

The `search_issues` tool span shows the full query, but the HTTP request
inside it only received the text before `#`, so GitLab searched for the wrong
string. Run the fixed version:

```powershell
$env:BROKEN_SEARCH="0"
python agent.py 223
```

Compare the two traces: same span name, different `gen_ai.tool.call.result`.

## 5. Screenshots to take in Sentry

1. **AI Agents dashboard** (Overview, Models, Tools)
2. **AI Spans view** of one trace (waterfall with model + tool calls)
3. The **broken tool call** (`BROKEN_SEARCH=1` run)
4. **Conversations view** (bonus)
5. Token usage / latency for one run

## 6. Demo (required: video or working link)

A 45-60 second screen recording is enough:

1. Run `python agent.py 223` (fixed version), show the output
2. Cut to the Sentry trace for that run
3. One line: what the agent does and what you fixed

On Windows: `Win + G` (Xbox Game Bar) or OBS Studio.

## 7. Submit

Write the post on dev.to using `post-template.md`, add the tags
`#devchallenge` and `#sentrychallenge`, and publish before
**December 27, 2026, 11:59 PM PST**.

## Notes

- The challenge requires participants to be 18+.
- One entry per person/team (teams up to 4).
- This post is not GitLab-related, so it doesn't earn GitLab contributor
  platform points; those are for GitLab contributions and GitLab-related
  content.
