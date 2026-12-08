# RAVN Intelligence Desk — Scope and Architecture

> **Status (December 7, 2026):** Company Scout and Ecosystem Researcher run from one manual Intelligence Desk trigger and share one run ID, while retaining separate results. The Compilation Engine is implemented as a manual run with its own result endpoint; the Critic and publishing workflow are not implemented.
>
> **Budget:** No paid source access or paid research infrastructure. Free sources can still have quota, availability, and deployment limits.

## 1. Product direction

RAVN follows public company activity and produces source-backed weekly updates about engineering, hiring, products, and official announcements. Company Scout investigates the target company; it does not replace the existing Weekly Lead or Signal Detector pipelines.

The editorial promise is to show what a company publicly did, what changed, and what evidence supports the account. Do not present speculation as fact.

## 2. Existing intelligence foundation

```text
Target setup and supplied source links
                 ↓
Kundali — initial company profile and baseline
                 ↓
Daily Radar — collected public events
                 ↓
Weekly Leads — current-week lead summaries and event IDs
                 ↓
Signal Detector — current leads + Kundali + historical weekly-lead matches
                 ↓
Detected signals
```

Historical matching belongs to the Signal Detector. Company Scout receives only Weekly Leads for its reporting week; it does not perform historical retrieval or repeat signal detection.

## 3. Company Scout v1

Company Scout researches the target’s supplied website and YouTube channel for the reporting week. It receives the target identity, website URL, week window, and that week’s Weekly Leads. It may also find company updates unrelated to those leads.

The user manually supplies a distinct `youtube_url` on the target. The existing target-link preview remains optional for its current fields and does not suggest YouTube URLs. Existing `web_social_url`, daily collection, and Kundali behavior remain unchanged.

The agent gets three tools:

1. `get_weekly_youtube_videos(week_start, week_end)` — public video metadata from the target’s channel for that week.
2. `get_youtube_transcript(video_id)` — a best-effort transcript for a video returned by the first tool.
3. `read_webpage(url)` — static page text and links; the agent chooses whether to read a returned link by calling the same tool again.

The website reader uses HTTPX and BeautifulSoup. It does not run a sitemap crawl, classify page relevance, or render JavaScript. The agent decides what is relevant. The reader enforces basic public-URL, redirect, timeout, and response-size limits.

Instagram and X are excluded from Company Scout because free access is unreliable or requires deployment credentials. This does not remove or change existing RAVN collection fields or behavior.

### YouTube limits

Video discovery uses the YouTube Data API and `YOUTUBE_API_KEY`. The transcript package is free but unofficial; transcripts can be absent, blocked, or unavailable from cloud-hosted IP addresses. No paid proxy is used. A transcript failure does not fail the whole Scout run.

## 4. Compilation Engine (implemented) and Critic (planned)

The earlier Research Analyst concept is split into an implemented Compilation Engine followed by a separate planned Critic.

### Compilation Engine

The Compilation Engine is an LLM-powered editorial workflow, not an autonomous research agent. It receives the Company Scout output, Ecosystem Researcher output, and Signal Detector output for the same target and reporting week. It does not search the web or change the upstream agents or their outputs.

- **Input assembly:** Python retrieves the exact input runs and supplies target/week/run metadata, source coverage and execution status, the original agent outputs as stored, and an application-built evidence index. It does not semantically parse or rewrite Scout/Ecosystem research. Signal references can be resolved through their existing lead and event IDs.
- **LLM work:** One compilation call aggregates, correlates, deduplicates, prioritizes, contextualizes, and writes independent stories. These are responsibilities of one LLM stage, not separate agents or calls. Connections should be presented as interpretations where the evidence does not establish causation. Global or historical context is optional per story.
- **Research boundary:** No external search tools. The compiler works from the supplied outputs and evidence index. Missing or failed inputs are coverage gaps, not evidence that nothing happened.
- **Output:** A weekly overview, prioritized `stories`, and `coverage_gaps`. Each story has a headline, summary, body, category, optional historical/global context, and `evidence_refs`.
- **Evidence references:** IDs are assigned by the application from available source records before compilation. The LLM may cite supplied IDs but must not invent IDs or target/week/run metadata. The source registry preserves original URLs and dates when available.
- **Output handling:** The structured output contract applies at the Compilation Engine boundary only; upstream outputs may remain JSON, Markdown, or natural language. Preserve the raw model response and attempt recovery when formatting is malformed. Validation should report or recover small structure/reference problems where possible instead of discarding otherwise usable stories.
- **Persistence:** Save each attempt in the existing intelligence run history and keep the latest result as a draft. The Compilation Engine does not publish directly.

### Current Compilation Engine implementation

- `POST /api/targets/{target_id}/intelligence/compilation/run` accepts the shared `intelligence_run_id` and an optional matching `signal_run_id`. The reporting week comes from the combined run. Unfinished or mismatched runs are rejected; a failed agent result is recorded as a coverage gap when another input is usable.
- `GET /api/targets/{target_id}/intelligence/compilation/runs/{run_id}` returns compilation status, the structured draft, selected input IDs, raw model response, evidence index, and non-blocking validation warnings. It is separate from the combined-agent run endpoint.
- The current compilation test calls OpenRouter with `OPENROUTER_API_KEY` and `nvidia/nemotron-3-ultra-550b-a55b:free`. The schema is included in the prompt; RAVN parses, repairs, and validates the returned JSON.
- Pydantic defines the output shape: `weekly_overview`, prioritized `stories`, and `coverage_gaps`. Each story contains a headline, summary, body, category, optional historical/global context, and evidence references. The LLM receives evidence IDs assigned by the application; references it makes up are retained with a warning.
- Source outputs are passed through unchanged. The context builder supplies their run/coverage metadata and tool-trace source records, plus Signal Detector signals and linked weekly leads/events. Validation checks the output schema and evidence IDs; unknown references become warnings and do not remove stories. `json-repair` is used only when the response cannot be parsed/validated as returned, and the raw response is retained.
- Each compilation attempt is stored in `intelligence_runs`; the latest draft for a target/week is stored in `intelligence_briefings`. An already-published briefing is preserved. No Alembic migration was needed. Drafts and attempt status are available from the compilation run endpoint; `GET /api/targets/{target_id}/briefings` still lists published rows only.
- Runs are manual and use the existing in-process FastAPI background task pattern. No Critic, publishing, or scheduled compilation was added. Tests were not run for this implementation.

### Critic

The later Critic receives the compilation draft and its evidence index. It assesses whether claims are supported, identifies contradictions or citation issues, and reports editorial concerns. It does not perform new research or publish. The revision procedure is not yet decided.

If there are no supported stories, the output may contain an empty `stories` list with an informative weekly overview and coverage gaps; it must not invent activity to fill the report.

## 5. Run and publication behavior

- `POST /api/targets/{id}/intelligence/run` starts Company Scout and Ecosystem Researcher in one background run for the last fully closed week. The agents run independently and store separate result/status entries under the same `run_id`; failure in one does not prevent the other from running.
- `GET /api/targets/{id}/intelligence/runs/{run_id}` returns both Company Scout and Ecosystem Researcher results for a combined run.
- `POST /api/targets/{id}/intelligence/compilation/run` compiles the shared intelligence run and optional same-week Signal Detector run. It does not re-run either agent.
- `GET /api/targets/{id}/intelligence/compilation/runs/{run_id}` returns the separate compilation attempt status and its draft or error.
- `GET /api/targets/{id}/briefings` returns published briefings only. A Scout run does not publish a briefing.
- If no successful Weekly Lead run exists for the week, Scout may still run without leads and should report that context gap. A successful run with zero leads is valid empty context.
- Ecosystem Researcher uses the same lead-context behavior and also receives current signals when a successful/no-signals Signal Detector run exists. Missing lead or signal data is passed as an unavailable context with an empty list.
- Each run preserves that agent's answer and includes a compact tool trace plus non-blocking date and citation review hints. Review hints do not reject findings or fail a run.
- Scout uses OpenRouter only, with three ordered free model choices for tool-capable requests. Other RAVN agents may continue using their existing provider setup.

The combined intelligence route runs Scout and Ecosystem Researcher together; compilation remains a separate manual run. No endpoint for Critic review exists yet.

## 6. Success criteria

Company Scout should choose useful pages and videos instead of calling every tool in a fixed sequence, cite original source URLs, preserve unknown dates as unknown, and continue when one source is unavailable. It can choose same-site paths; external pages must be linked from a page it read. Page caching and a generous unique-page cap prevent repeat fetching and runaway browsing without choosing pages for the agent. Existing daily and weekly analysis must remain unchanged.
