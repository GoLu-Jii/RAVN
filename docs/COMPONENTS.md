<img src="./diagrams/dfd_level-1.png" alt="DFD Level 1" width="550">

# RAVN — Component Specification

## 1. Auth Handler (Implemented)

- **Trigger:** Sign-up, login, or session validation on each request
- **Input:** User credentials or session token
- **Output:** Hashed/verified passwords, issued session tokens (JWT), validated tokens on protected routes, identified requesting user → scopes every downstream action to that user
- **Feeds:** User identity → Onboarding Handler and Dashboard/UI

---

## 2. Onboarding Handler (Implemented)

- **Trigger:** User submits a company website URL
- **Input:** Company website URL
- **Output:** Confirmed set of source URLs (GitHub org, ATS board, blog, web/social) → handed to Kundali builder; also saved as the target's known sources
- **Feeds:** Confirmed sources → Kundali Builder (background trigger) and Event Store (target registry entry)

---

## 3. Kundali Builder (Implemented)

- **Trigger:** Immediately after onboarding confirmation (runs in background or synchronously via `?sync=true`); target shows "building" in dashboard meanwhile.
- **Input:** Confirmed source URLs for that target (GitHub, ATS/careers, blog, web/social).
- **Process:**
  - Multi-track ingestion across GitHub (repos, commit activity, language byte-counts), ATS APIs / career pages (active job requisitions), technical blogs (RSS/Atom with `trafilatura` HTML article fallback), and web/social snapshots.
  - Multi-provider LLM synthesis pass: requests for `openai/gpt-oss-120b` route to Groq first, then Gemini, then OpenRouter, producing a structured competitive intelligence dossier (`executive_summary`, `strategic_focus_areas`, `cross_signal_correlations`, `predictive_outlook`).
- **Output:** The Day 0 profile — empirical signals (`tech_stack`, 52-week `cadence_baseline`, `recent_commits`, `ats_postings`, `blog_status`, `web_social_status`) and strategic intelligence dossier (`focus_areas`) persisted via idempotent DB upsert.
- **Feeds:** Finished Kundali profile &rarr; database; flips target status to "ready". Accessible via dedicated endpoints: `/targets/{id}/kundali/raw`, `/targets/{id}/kundali/synthesis`, and `/targets/{id}/kundali`.

---

## 4. Daily Collector (Implemented; automated tests added)

Automated `unittest` coverage includes date parsing, source-date boundaries, repeat-run deduplication,
baseline behavior, past-date collection, per-source date parsing, and startup catch-up.

- **Trigger:** Scheduled for 11:59 PM Asia/Kolkata once per day for ready targets, or manually via `POST /targets/{id}/daily/collect`; each source is handled independently.
- **Input:** Target's confirmed source URLs and an Asia/Kolkata calendar date (12:00 AM through 11:59 PM). Repeated manual runs use the same date and deduplicate stored events.
- **Output:** Source-dated commits, job posts, and blog posts; current-day web/social changes; and current-day undated ATS/blog items with first-observed dates. Events carry `date_basis` (`source` or `first_observed`); no LLM synthesis is run in this stage.
- **Feeds:** Dated events must fall on the requested Asia/Kolkata calendar date. The first successful current-day ATS/blog snapshot baselines genuinely undated listings; newly appearing undated listings on later runs are stored with their first-observed time. Known URLs, detail-fetch failures, and candidates beyond the lookup cap are `not_checked`, excluded from event storage and `undated_items`, and counted separately in the collection result. Past-date collection skips undated items and web/social with an explanatory status because those cannot be reconstructed. The daily summary stores per-source status, event count, genuinely undated-item count, and highlight. First-run web snapshots are also baseline.
- **Dates:** The shared `_parse_date` helper handles datetimes, date-only values, ISO strings (including `Z`), RFC-style strings, epoch seconds/milliseconds, and feedparser `struct_time`. Aware timestamps are assigned to the Asia/Kolkata calendar date; naive datetimes are treated as UTC; date-only values keep their date.
- **ATS/blog dates:** Greenhouse `updated_at` is only a candidate pre-filter; the individual job API's `first_published` determines the source date. The HTML ATS fallback reads JSON-LD `JobPosting.datePosted` from unseen job pages, capped at 20 detail lookups per source collection. Blog feeds fall back through `published`, `published_parsed`, `updated`, and `updated_parsed`; HTML article dates come from listing `<time>` metadata or trafilatura article metadata.
- **Highlights:** Each source/date highlight joins up to the three newest event one-liners and reports any remaining event count. It is formatting, not LLM-generated analysis.
- **History:** `GET /targets/{id}/daily/summaries` reads the four highlights for a date; `/daily/summaries/dates` lists dates with stored summary records. Historical baseline-only dates have `baseline_only` status; missing historical summaries report `not_recorded` because collection status cannot be inferred.
- **Current source-date limitation:** The configured ready targets currently resolve to one unique ATS and blog URL (Stripe). A live 2026-11-06 check found source dates for all 6 ATS fallback listings and all 5 blog entries returned in the sample; the previous 2026-11-05 run saw 5/5 ATS and 15/15 blog items without parsed dates before detail-page date extraction. Current-day first-observed dates mean when RAVN noticed an item, not when the employer published it. Past-date runs do not assign current observation times to historical days. These samples should not be generalized to other companies.
- **Tagging boundary:** Events currently receive fixed source/type labels only; semantic product/topic tagging is not implemented. The Weekly Lead Detector classifies evidence through the configured LLM and preserves event citations.
- **Recovery boundary:** After starting the 23:59 scheduler, the app checks each ready target in a background thread for the latest three completed dates with no daily summary row or with all four sources failed, then collects those gaps. Configure the count with `RAVN_DAILY_CATCHUP_DAYS` (default `3`). Catch-up and scheduled collections share a process-local lock. This is idempotent through daily summaries and event deduplication. Past-date catch-up can recover source-dated GitHub, ATS, and blog items; it skips web/social snapshots and undated first-observed items. It cannot recover source items that have since been removed, and multi-process scheduler ownership has not been configured.

---

## 5. Event Store (Implemented)

- **Trigger:** Passive; written by the Kundali builder and daily collector, read by APIs and weekly analysis.
- **Holds:** users, targets, Kundali snapshots, daily events, source checkpoints, daily source summaries, event embeddings, weekly lead runs/vectors, and separate signal runs/outputs.
- **Daily read API:** owner-scoped event feed/detail and four source/date summaries. Baseline events are hidden from the feed.
- **Weekly records:** `weekly_lead_runs` keeps lead-extraction attempts; `weekly_leads` stores validated leads, source event IDs, week date, and vector.
- **Signal records:** `signal_detection_runs` keeps signal attempts and evidence snapshots; `detected_signals` stores current/historical lead citations, types, confidence, and rationale.
- **Embeddings:** `event_embeddings` stores versioned 256-dimensional Voyage vectors. Embeddings are generated by the MongoDB Atlas-hosted Voyage API; PostgreSQL/pgvector in the existing Supabase database remains the vector store. SQLite uses JSON vectors for offline tests.

---

## 6. Weekly Lead Detector (Baseline Implemented)

The analysis week is Monday through Sunday by Asia/Kolkata `collection_date`. The scheduled job runs Monday at 02:00 Asia/Kolkata for the prior closed week. Manual runs use the same pipeline and can select a Monday start date.

- **Input:** All non-baseline events collected during the selected week, each with database ID, collection date, source, and `raw_content`.
- **Process:** Send every event in the full weekly snapshot to the configured LLM, splitting into bounded requests when needed without omitting raw content. Validate citations per batch and merge exact duplicate descriptions across batches. The prompt prioritizes important leads and asks the model to return fewer complete items if output tokens are limited. Embed each lead's description using Voyage.
- **Output:** One vector row per lead, associated with target, Monday week date, and source event IDs. An empty week still calls the LLM and stores `{"leads": null}` without creating vectors; events with no supported leads use `{"leads": []}`.
- **Failure safety:** Every attempt is retained. Failed runs never replace the previous current lead set; a successful rerun atomically supersedes it.
- **API:** `POST /targets/{id}/weekly/run`, `GET /targets/{id}/weekly`, `GET /targets/{id}/weekly/{week_start}`, and `GET /targets/{id}/weekly/{week_start}/runs` (all owner-scoped).
- **Boundary:** The Weekly Lead Detector does not compare weeks or include the Kundali. The daily collection and event-embedding path is unchanged.
- **Scheduling:** Monday 02:00 Asia/Kolkata with one retry for retryable failures; manual runs remain enabled for development. Scheduler and run lock are process-local.

---
## 7. Signal Detector (Baseline Implemented)

The Signal Detector runs after the weekly lead stage and operates on saved lead vectors, not raw daily events.

- **Trigger:** Monday 04:00 Asia/Kolkata; manual owner-scoped run is available.
- **Handoff:** Requires the current successful weekly run. If it is absent or running, checks repeat at 30-minute intervals for three total checks. The first retryable weekly failure may receive one retry; a second failure skips signal detection.
- **Input:** Current Kundali baseline, all current-week leads, and up to three similar leads per current lead from the prior 12 weeks for the same target. Candidate matches include their dates, similarity, and retrieval context.
- **Budget:** Preserve the Kundali and current leads. Trim historical candidates oldest-first to stay within the configured default 49,000-byte conservative byte ceiling (a conservative proxy for the below-50,000-token cap); fail if the required baseline/current evidence alone is too large.
- **Output:** Typed signals with qualitative confidence/rationale and validated current/historical lead citations. Historical pattern types require historical citations. Empty current weeks still call the LLM with empty current/history lists.
- **Storage:** Separate `signal_detection_runs` and `detected_signals` tables. Failed attempts preserve the previous current signal set; successful reruns supersede it without deleting history.
- **API:** `POST /targets/{id}/weekly/signals/run`, `GET /targets/{id}/weekly/{week_start}/signals`, and `GET /targets/{id}/weekly/{week_start}/signals/runs` (owner-scoped).

---
## 8. Intelligence Desk Compilation Engine (Implemented); Critic (Planned)

- **Agent trigger:** `POST /api/targets/{target_id}/intelligence/run` runs Company Scout and Ecosystem Researcher in one background run. Both results have separate statuses and outputs under the same run ID; one agent failure does not stop the other.
- **Input:** The combined Intelligence Desk run ID and an optional Signal Detector run ID for the same target and week. Compilation can proceed with partial agent results; unavailable or failed inputs appear as coverage gaps if at least one usable output remains.
- **Input builder:** Python retrieves the runs, preserves the existing Scout/Ecosystem outputs as stored, attaches execution/coverage metadata, and supplies application-assigned evidence IDs. It resolves Signal Detector lead references to their existing lead/event evidence. It does not interpret the research content.
- **Compilation Engine:** Manual `POST /api/targets/{target_id}/intelligence/compilation/run`. A Gemini call, without web-search tools, aggregates, correlates, deduplicates, prioritizes, contextualizes, and writes independent stories. Pydantic structured output contains a weekly overview, stories, and coverage gaps.
- **Input assembly:** The caller supplies the combined `intelligence_run_id` and optionally `signal_run_id`. Python uses the week stored on the combined run, preserves upstream Scout/Ecosystem outputs, adds coverage status and application-assigned evidence IDs, and resolves Signal Detector references to leads/events.
- **Output recovery:** The strict output contract applies only to compilation; upstream outputs are unchanged. The raw response is retained; `json-repair` is a fallback for malformed output. Unknown evidence references are reported as warnings, without discarding the stories.
- **Model/configuration:** Compilation test uses OpenRouter with `OPENROUTER_API_KEY` and `nvidia/nemotron-3-ultra-550b-a55b:free`. The JSON schema is included in the prompt because this model does not accept OpenRouter `response_format`; parsed output is still validated and repaired by RAVN. Uses `openai` and `json-repair` packages.
- **Critic:** A separate planned review receives the draft and evidence index, assesses support, contradictions, citations, and editorial quality, and does not research or publish. Revision behavior remains undecided.
- **Storage/publication:** Each attempt and raw response are stored in `intelligence_runs`; the latest draft is stored in `intelligence_briefings`. Published briefings are preserved. `GET /api/targets/{target_id}/intelligence/compilation/runs/{run_id}` returns compilation status and its draft or error. `GET /api/targets/{target_id}/intelligence/runs/{run_id}` is for combined Company Scout and Ecosystem Researcher results. The briefings endpoint lists published rows only. There is no Critic or publishing flow yet.
- **Low-activity week:** An empty stories list with an informative overview and coverage gaps is valid; the system must not invent a story to fill the report.

---

## 9. PDF Exporter (Planned)

- **Trigger:** User requests export (on-demand only, not auto-run weekly)
- **Input:** An approved company briefing after Critic review and a later approval flow are implemented
- **Output:** A downloadable PDF file

---

## 10. Dashboard/UI (Planned)

- **Trigger:** User opens the app
- **Input:** One-liners from daily collector, full detail from event store (on drilldown), approved company briefings — all scoped to the logged-in user's own targets via Auth Handler
- **Output:** Nothing downstream — this is the terminal, user-facing display layer
- **Features:** Shows one-liner daily feed (with drilldown to full raw event detail), target status/Kundali profile, weekly digests, and export action

---

## Additional Product Decisions

- **Target Deletion:** Planned full purge — all target data removed from the database. No target-delete endpoint is implemented yet.
- **PDF Export:** On-demand only, generated when the user requests it.

---
