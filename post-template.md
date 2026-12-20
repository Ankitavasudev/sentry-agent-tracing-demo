---
title: "Tracing my first AI agent with Sentry: wrong search results, wasted tokens"
published: false
tags: devchallenge, sentrychallenge, ai, agents
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

A small issue-triage agent for GitLab's public issue tracker. Given an issue
number, it:

1. fetches the issue (tool call)
2. searches for similar issues (tool call)
3. asks an LLM for a summary, suggested labels and a priority (model call)

It's ~120 lines of Python, built to be simple enough that I could actually
understand every span in the trace.

## Demo

<!-- Put your 45-60s video link here, or a working link if you deployed it. -->
Video: <link>

## Code

<https://github.com/Ankitavasudev/...> <!-- optional -->

## How I Traced My Agent with Sentry

I used the Python `sentry-sdk` with tracing enabled and the OpenAI
integration (the agent calls an OpenAI-compatible API). Each run creates one
trace that contains:

- `fetch_issue` and `search_issues` tool spans
- the model span with prompt/completion tokens
- any exception captured during the run

<!-- Mention what you saw on the AI Agents dashboard: Overview, Models, Tools. -->

## What the Traces Showed

### 1. How the agent performs (latency, tokens, cost)

<!-- Fill in real numbers from Sentry for one run. -->

- Total latency per issue: ... s
- Prompt tokens: ... / completion tokens: ...
- The model call was the slowest span; tool calls were fast.

### 2. What went wrong

My `search_issues` tool pasted the query straight into the URL. The issue
title contains `#223`, and everything after `#` is a URL fragment - so GitLab
only received the text before it. The search silently returned wrong
results. In the trace, the span description showed the full query, but the
HTTP request inside the span was truncated.

### 3. How I fixed it

I passed the query with `params={"search": query}` instead of building the
URL by hand. Comparing the two traces side by side makes the fix obvious:
same span name, correct search results.

## Traces and Screenshots

<!-- Required: paste Sentry screenshots here. -->

![AI Agents overview](...)

![Trace with tool and model spans](...)

![Broken tool call](...)

## Bonus

<!-- Optional: Conversations view, broken tool calls, wasted tokens. -->
