# RAVN Agent Progress

This is the append-only progress log for RAVN's research and editorial agents. Each entry records the implementation state at the end of its date. A dated snapshot does not mean every listed file was written on that date.

## 2026-11-27 — Company Scout

**Status: Implemented as a manually triggered, target-scoped research agent.** Company Scout gathers candidate findings about one company's public activity during a Monday–Sunday reporting week. It can use that week's Weekly Leads as context and may find relevant company activity beyond those leads. It is a collection/research stage; it does not perform semantic fact verification, choose the final top stories, write the final weekly headlines, or publish a briefing.

### Agent and inputs

- Implementation: `app/intelligence_desk/agents/company_scout.py`.
- Uses LangChain `create_agent()` to run one model with the target-scoped tools. The model chooses which tools to call; there is no fixed sequence.
- Receives target ID for tool construction, company name, saved website URL, reporting week, Weekly Lead summaries/IDs, and a lead-context status (`available` or `unavailable`).
- The API selects the last fully closed Monday–Sunday week in Asia/Kolkata. The agent function itself accepts explicit week start/end values, but the current HTTP run endpoint does not expose a week override.
- A successful Weekly Lead run with no leads is valid empty context. If no successful current Weekly Lead run is available, Scout still runs with an empty lead list and an unavailable-context note.
- The system prompt asks for JSON containing `summary`, `findings`, and `coverage_notes`. Each finding is requested to contain an observation, relevance, source URLs, and `published_at` (null if unknown). It allows useful older or undated material when clearly labeled as context.
- Findings are candidate research output. The model is instructed to use information returned by the tools, distinguish publication dates from page-view dates, preserve unknown dates, and mention coverage gaps. The implementation does not independently determine whether the finding's claim is true.

### Research tools

`app/intelligence_desk/tools/company_scout_tools.py` provides exactly three read-only tools, bound to a target. The model does not receive a target ID argument for each call.

1. **`get_weekly_youtube_videos(week_start, week_end)`**
   - Reads the target's user-supplied `youtube_url` and `YOUTUBE_API_KEY`.
   - Resolves YouTube `@handle`, channel ID, or legacy username URLs; reads the channel uploads playlist and fetches video metadata.
   - Filters publication timestamps to the requested Monday–Sunday window after converting them to Asia/Kolkata. Returns video ID, title, description, URL, and publication timestamp, newest first.
   - Checks at most 10 playlist pages (up to 50 playlist items per page). Returns `partial` if another page remains after the cap; otherwise `checked`.
   - Returns `not_configured` when the target has no YouTube URL and `unavailable` for a missing API key or lookup/API error.

2. **`get_youtube_transcript(video_id)`**
   - Accepts only a video ID returned by the weekly-video tool in the same tool-factory/run instance.
   - Uses the free, unofficial `youtube-transcript-api` package. Prefers English when available, otherwise returns the first available language and its code.
   - Returns transcript text up to 12,000 characters, with a truncation flag. Missing, blocked, or inaccessible transcripts return `unavailable`; this does not itself fail the full Scout run.

3. **`read_webpage(url)`**
   - Starts from the target's saved website. It permits paths on that same host and external URLs only when a previous page returned them as links.
   - Uses HTTPX and BeautifulSoup to fetch static HTML, extract title and visible text, read a small set of explicit publication-date metadata fields, and return up to 30 links with anchor text. It does not run JavaScript or a sitemap crawler.
   - Bounds: 10-second request timeout, 1 MB response body, 8,000 characters of page text, five redirects, and 20 unique page reads per run. Repeated reads use an in-memory per-run cache.
   - Rejects non-HTTP(S), local/private destinations, unsafe redirects, and Instagram/X/Twitter hosts. Empty, blocked, non-HTML, or otherwise failed pages return `unavailable` with a compact diagnostic.

### Model and configuration

- Company Scout uses OpenRouter through `langchain-openai`'s `ChatOpenAI` compatibility client; it does not use Groq.
- Required model credential: `OPENROUTER_API_KEY`.
- OpenRouter is given a three-model free fallback list, in this order:
  1. `baidu/ernie-5.5-flash-preview:free`
  2. `nvidia/nemotron-3-ultra-550b-a55b:free`
  3. `nvidia/nemotron-3.5-super-vl:free`
- The client is configured with temperature 0 and `max_retries=0`; the ordered model list is sent as OpenRouter's `models` fallback array. Free-model availability and limits can change.
- YouTube configuration is optional for a target but needs `YOUTUBE_API_KEY` to fetch videos. The target's `youtube_url` is stored separately from its main website URL.
- Relevant installed packages already listed in `requirements.txt`: `langchain`, `langchain-openai`, `httpx`, `beautifulsoup4`, and `youtube-transcript-api`. `groq` remains in the shared requirements file for other project code; Company Scout does not import it.

### API and run lifecycle

Implemented in `app/intelligence_desk/routes.py`, mounted under `/api/targets/{target_id}` and protected by target ownership:

- **`POST /api/targets/{target_id}/intelligence/run`** — accepts a ready target, selects the last closed week, creates a `queued` run row, and schedules execution with FastAPI `BackgroundTasks`. The request returns before research finishes. Execution moves through `running` to `succeeded` or `failed` and stores timestamps/result/error.
- **`GET /api/targets/{target_id}/intelligence/runs/{run_id}`** — returns status, result, error, selected dates, and timestamps for that target's run.
- **`GET /api/targets/{target_id}/briefings`** — lists only rows marked `published`, with limit/offset pagination. There is currently no implemented Editor/publishing flow that creates and publishes these briefings.

Runs are manual only; there is no Company Scout scheduler. Background tasks run in the API process, so this is not a durable external job queue.

### Persistence and result shape

- `app/intelligence_desk/models.py` defines `IntelligenceRun` and `IntelligenceBriefing`.
- `intelligence_runs` stores target, week dates, status, JSON result, error, and created/started/finished timestamps.
- `intelligence_briefings` stores one target/week briefing content row with draft/published status and publication timestamp; target/week is unique.
- Migration `alembic/versions/c16d8e7a4b29_add_intelligence_runs_and_briefings.py` creates these tables. Migration `d4b19f6e2a73_add_youtube_url_to_targets.py` adds the target's nullable YouTube URL.
- A successful run result preserves the model's raw final answer as `final_output`, plus a compact `trace` of model/tool calls and tool statuses. Whole webpage and transcript bodies are not copied into the trace.
- A non-blocking `review` annotates whether a parseable finding's date is `in_period`, `outside_period`, or `unknown`, and whether each cited URL appeared in a checked tool result. This is provenance/date metadata only: it does not verify that the cited page supports the claim, remove findings, rewrite the answer, or fail the run.
- The JSON response shape is requested in the system prompt, not enforced by a strict Pydantic output schema. Non-JSON model output is preserved; the run can still be marked `succeeded`, with `review.json_parsed` false.

### Current tests and observed run

- Existing unittest files: `tests/test_company_scout_agent.py`, `tests/test_company_scout_tools.py`, and `tests/test_intelligence_routes.py` (19 test methods across these files at this snapshot).
- Coverage includes the three-model OpenRouter setup and missing key; target-scoped three-tool factory; YouTube week/timezone filtering and configuration; transcript input/language handling; webpage extraction, link restrictions, cache and page cap; route lead-context behavior; run trace compaction; and non-blocking date/citation review.
- The tests use mocked providers/network/database sessions. This entry does not claim a fresh test run on 2026-11-27.
- Observed live run 9 for target 5 and week `2026-11-16`–`2026-11-22` completed with `succeeded`. It produced two dated in-week research candidates plus undated/month-dated or adjacent-period context, and its trace reported YouTube as `not_configured`. This demonstrates one successful run, not complete source coverage or independently verified facts.

### Not implemented in this entry

- Ecosystem Researcher, final Intelligence Editor, final weekly headlines/top-finding selection, and briefing publishing.
- A semantic Fact-Checker or independent fact-verification stage. Company Scout's `review` is not such a verifier.
- Instagram/X collection, paid source access, historical RAG for Scout, a sitemap/crawl framework, LangGraph orchestration for the Intelligence Desk, or a durable background queue.
- No project-specific agent-step/time budget is configured; operation relies on framework defaults plus the individual tool/page limits above.

## 2026-11-28 — Next agent work log

**Planned next agent:** Ecosystem Researcher (confirm scope before implementation).

The current repository contains an empty `app/intelligence_desk/agents/ecosystem_researcher.py` placeholder. No Ecosystem Researcher behavior is implemented as of this entry. Append dated progress below as decisions and implementation are completed.

### Progress entries

<!-- Append new dated entries below. Record the implemented behavior, files, inputs/outputs, dependencies, tests actually run, and remaining gaps. -->

### 2026-11-28 — Ecosystem Researcher implementation

**Status: Implemented in the existing intelligence run, with separate agent output and independent input.** The existing `POST /api/targets/{target_id}/intelligence/run` now starts Company Scout and Ecosystem Researcher for the same last-closed week. The current run record stores each agent's status, result, and error under its own key. The agents run sequentially in the same FastAPI background task; an error from one is caught separately and does not prevent the other from running. Overall status is `succeeded`, `partial`, or `failed` depending on their individual results.

#### Ecosystem Researcher

- Agent: `app/intelligence_desk/agents/ecosystem_agent.py`, using LangChain `create_agent()` and OpenRouter via `ChatOpenAI`.
- Its only RAVN research context is the selected week's Weekly Leads and current Detected Signals, with availability statuses. It is not given Company Scout findings or output.
- Its prompt asks for broad collection of plausible, source-backed technology developments related to those topics, prioritizing shared topics and excluding only clearly unrelated material. It requests JSON with a summary, findings, and coverage notes. Findings request observations, original source URLs, publication dates, and related lead/signal IDs. This JSON is prompt-guided, not schema-enforced; Fact Checker and publishing are not implemented.
- Model fallback order: `nvidia/nemotron-3.5-lightning:free`, `particle-ai/particle-1:free`, and `google/gemma-4-26b-a4b-it:free`. Gemma is used as the third chat/tool-capable fallback because Perplexity Decider V1.3 from the unused-model list uses a different decisions API and cannot serve as a LangChain chat/tool model.

#### Exa tools and configuration

- `app/intelligence_desk/tools/ecosystem_tools.py` defines `search_web(query, objective)` and `read_webpage(url)` as read-only Exa REST tools. Search returns titles, original URLs, publication dates, authors, and highlights. Page reading retrieves text and metadata through Exa Contents. A page URL must have been returned by search in the current run; repeat reads are cached in memory for that run.
- Uses the existing `httpx` dependency; no new package or database table was added. `EXA_API_KEY` is documented in `.env.example` and must be supplied in `.env` for live search.
- Search requests do not hard-filter publication dates. The agent is asked to distinguish reporting-week developments from older context and preserve unknown dates, leaving final verification to the later Fact Checker.

#### API inputs and result behavior

- The route selects the current successful/no-signals `SignalDetectionRun` for the same target and week, alongside the current successful/no-events Weekly Lead run. Missing or failed source runs are passed as unavailable context with an empty list.
- Both agent result objects are stored independently inside the existing `IntelligenceRun.result`; no schema migration was needed. The run-status endpoint returns both under `result.company_scout` and `result.ecosystem_researcher`.
- The existing non-blocking review annotates Ecosystem finding dates and whether their URLs appeared in checked tool results. It does not verify claims, discard findings, or publish a briefing.
- This is a sequential in-process FastAPI background task, not a durable queue. Instagram/X, Fact Checker, final report composition, and publishing remain unimplemented.
- Tests were not run for this implementation.

## 2026-11-29 — Separate demo agent runs; Research Analyst planned

**Status: Company Scout and Ecosystem Researcher can now be triggered independently.** The combined endpoint was removed for demo runs so testing one agent does not also spend calls on the other.

- `POST /api/targets/{target_id}/intelligence/company-scout/run` runs only Company Scout.
- `POST /api/targets/{target_id}/intelligence/ecosystem/run` runs only Ecosystem Researcher with the selected week's Weekly Leads and Detected Signals, never Company Scout output.
- Both endpoints create an `IntelligenceRun` and use the existing `GET /api/targets/{target_id}/intelligence/runs/{run_id}` status/result endpoint. Each run result contains only the invoked agent's entry. No migration was needed.
- The combined one-call flow is deferred until both agents are ready to run together.
- The attached workflow image defines the next planned agent as **Research Analyst**, which will consume both agents' outputs, verify research, filter noise, connect developments, resolve contradictions, and consolidate evidence into headlines, developments, context, and sources for a company-wise weekly briefing. This is planning only; no Research Analyst or publishing code was added.
- Tests were not run for this API change.

## 2026-11-30 — Compilation Engine and Critic design

**Status: Design agreed; implementation has not started.** This design supersedes the single Research Analyst / LangGraph narrator plan above. Company Scout and Ecosystem Researcher remain separate, unchanged components. Company Scout currently researches the supplied website and YouTube; Instagram and X are excluded.

### Compilation Engine

- It receives the stored Company Scout output, Ecosystem Researcher output, and matching Signal Detector output for the same target and reporting week. Existing Scout/Ecosystem content is passed through as stored, whether JSON, Markdown, or natural language; this stage does not require changes to their prompts or result formats.
- Python retrieves the selected runs and assembles target, week, run IDs, coverage/execution status, and an evidence index. It does not semantically interpret or rewrite the research. Signal lead references can be resolved to their existing lead/event records.
- Application-assigned evidence IDs are included in the input. The LLM may cite those IDs but must not make up IDs or run metadata. Original URLs and dates are retained in the evidence index where available.
- One LLM call, without external research tools, performs aggregation, correlation, deduplication, prioritization, contextualization, and story composition.
- Proposed output is a weekly overview, prioritized stories, and coverage gaps. Proposed story fields are headline, summary, body, category, optional historical/global context, and evidence references. The exact output schema remains open.
- The strict structured-output contract applies only to this stage. Preserve the raw model response and attempt recovery of malformed structured output. Minor parsing/reference problems should not cause otherwise usable stories to be silently discarded. This is structural handling, not factual verification.
- Save a draft and execution history; do not publish directly. Exact endpoint and storage mapping remain open.

### Critic

- A separate later stage reviews the draft against the supplied evidence index for unsupported claims, citation problems, contradictions, and editorial quality.
- It does not perform new research or publish. The revision procedure has not been decided.

No Compilation Engine, Critic, evidence-index builder, output-recovery logic, or publishing workflow was implemented in this update. No tests were run because this was a documentation-only design update.

## 2026-11-30 — Compilation Engine implementation

**Status: Compilation Engine implemented for manual draft generation; Critic and publishing remain planned.** The earlier entry records the design state before implementation later on the same date.

- Added `app/intelligence_desk/compilation/` with a request/output schema, prompt, same-target/week context builder, Gemini client, response recovery/validation, and background persistence.
- Added owner-scoped `POST /api/targets/{target_id}/intelligence/compilation/run`. The caller can provide a Monday `week_start` and exact run IDs for Company Scout, Ecosystem Researcher, and Signal Detector. At least one run ID is required; omitted or failed inputs are represented as coverage gaps when another selected input is usable.
- Compilation is currently being tested through OpenRouter with `OPENROUTER_API_KEY` and `nvidia/nemotron-3-ultra-550b-a55b:free`. Its JSON schema is included in the prompt and the result is validated by RAVN; the agent has no research tools.
- Existing Scout/Ecosystem outputs are passed through as stored. The context builder adds target/week/run information, tool-trace source records, application-assigned evidence IDs, and Signal Detector leads/signals with their source events.
- The Pydantic response contains `weekly_overview`, `stories`, and `coverage_gaps`. `json-repair` is used only if direct schema parsing fails. Unknown evidence IDs are retained with warnings instead of rejecting stories; raw model text is stored for inspection.
- Attempts and results use the existing `intelligence_runs` model. The latest draft uses `intelligence_briefings`; already-published briefings are preserved. The shared run endpoint exposes compilation status and result. No database migration was required.
- No Critic, automatic scheduling, or publishing behavior was added. No tests were run for this implementation.

## 2026-11-30 — Restore one shared Scout/Ecosystem run

**Status: Both research agents now start from one API call and share one `IntelligenceRun` ID.** This supersedes the November 29 demo-only split.

- `POST /api/targets/{target_id}/intelligence/run` starts both agents for the same reporting week. The existing GET run endpoint returns their separate statuses, outputs, traces, and errors under that single run ID.
- The agents remain independent in result handling: each is attempted even if the other fails, and the overall run is `succeeded`, `partial`, or `failed` based on their outcomes.
- Compilation now accepts the shared `intelligence_run_id` plus an optional matching `signal_run_id`; it gets the week from the shared run record. The two separate agent POST routes were removed.
- No schema migration was needed. Tests were not run for this route change.
