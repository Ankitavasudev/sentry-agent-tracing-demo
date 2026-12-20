"""Build a static HTML triage report -> _site/index.html

The GitLab data is fetched live; the triage answer comes from the agent
(mock when MOCK_LLM=1, which is what CI uses since it has no LLM key).
"""

import html
import json
import os

os.environ.setdefault("MOCK_LLM", "1")

import agent  # noqa: E402

ISSUES = [223, 213, 261]
OUT_DIR = "_site"


def card(iid: int) -> str:
    issue = agent.fetch_issue(iid)  # live GitLab data
    final = agent.run_agent(iid)
    try:
        triage = json.loads(final)
    except (json.JSONDecodeError, TypeError):
        triage = {"summary": final, "labels": [], "priority": "-", "reason": ""}

    issue_url = (
        f"https://gitlab.com/{agent.PROJECT}/-/work_items/{issue['iid']}"
    )
    real_labels = "".join(
        f"<span class='tag real'>{html.escape(x)}</span>" for x in issue["labels"]
    ) or "<span class='muted'>none</span>"
    suggested = "".join(
        f"<span class='tag'>{html.escape(x)}</span>" for x in triage.get("labels", [])
    )
    return f"""
    <article class="card">
      <header>
        <span class="iid">#{issue['iid']}</span>
        <a href="{issue_url}" target="_blank" rel="noopener">{html.escape(issue['title'])}</a>
        <span class="state">{html.escape(issue['state'])}</span>
      </header>
      <p class="summary">{html.escape(triage.get('summary', ''))}</p>
      <div class="row"><b>Priority</b> <span class="prio">{html.escape(str(triage.get('priority', '-')))}</span></div>
      <div class="row"><b>Why</b> {html.escape(str(triage.get('reason', '')))}</div>
      <div class="row"><b>Labels now</b> {real_labels}</div>
      <div class="row"><b>Suggested</b> {suggested}</div>
    </article>"""


def main() -> None:
    cards = "\n".join(card(iid) for iid in ISSUES)
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Issue Triage Agent - report</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 2rem 1rem; font: 16px/1.5 system-ui, sans-serif;
         background: #111418; color: #e6e9ee; }}
  main {{ max-width: 860px; margin: 0 auto; }}
  h1 {{ font-size: 1.6rem; margin: 0 0 .25rem; }}
  .sub {{ color: #9aa4b2; margin: 0 0 1.5rem; }}
  .note {{ background: #1c2230; border: 1px solid #2c3547; border-radius: 10px;
          padding: .75rem 1rem; margin-bottom: 1.5rem; color: #b9c4d4; font-size: .9rem; }}
  .card {{ background: #171b22; border: 1px solid #262d3a; border-radius: 12px;
          padding: 1rem 1.25rem; margin-bottom: 1rem; }}
  .card header {{ display: flex; gap: .5rem; align-items: baseline; flex-wrap: wrap; }}
  .iid {{ color: #7aa2ff; font-weight: 700; }}
  .card a {{ color: #e6e9ee; text-decoration: none; font-weight: 600; }}
  .card a:hover {{ text-decoration: underline; }}
  .state {{ font-size: .75rem; color: #6f7a8a; border: 1px solid #2c3547;
           padding: 0 .4rem; border-radius: 999px; }}
  .summary {{ margin: .6rem 0; color: #c7d0dc; }}
  .row {{ margin: .3rem 0; font-size: .9rem; color: #b9c4d4; }}
  .row b {{ color: #e6e9ee; margin-right: .4rem; }}
  .prio {{ background: #3a2a12; color: #ffb454; padding: 0 .5rem;
          border-radius: 999px; font-weight: 700; }}
  .tag {{ display: inline-block; background: #1f2a44; color: #9db9ff;
         border-radius: 999px; padding: 0 .55rem; margin: .1rem .2rem .1rem 0;
         font-size: .8rem; }}
  .tag.real {{ background: #1d3326; color: #8fe0a8; }}
  .muted {{ color: #6f7a8a; }}
  footer {{ margin-top: 2rem; color: #6f7a8a; font-size: .8rem; }}
</style>
</head>
<body>
<main>
  <h1>Issue Triage Agent</h1>
  <p class="sub">GitLab issues -> tools -> LLM triage, traced with Sentry Agent Tracing.</p>
  <div class="note">
    GitLab issue data on this page is fetched live from
    <code>{html.escape(agent.PROJECT)}</code>. The triage answers are a
    <b>dry run</b> (mock model, no LLM key in CI). Run it with a real key to get
    real suggestions.
  </div>
  {cards}
  <footer>Built by the dry-run GitHub Actions workflow. Source:
    <a href="https://github.com/Ankitavasudev/sentry-agent-tracing-demo">Ankitavasudev/sentry-agent-tracing-demo</a>
  </footer>
</main>
</body>
</html>"""
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    print(f"wrote {OUT_DIR}/index.html")


if __name__ == "__main__":
    main()
