# RAVN — Build Progress Tracker

Last updated: 2026-11-09

Records implementation details that have been written and verified; the final section names the remaining planned components.

---

## app/db/base.py
- `Base` — SQLAlchemy declarative base, shared by all models.

## app/db/database.py
- `engine` — SQLAlchemy engine, connected via `DATABASE_URL` (SQLite, `sqlite:///./ravn.db`),
  loaded from `.env`. Uses `connect_args={"check_same_thread": False}` (SQLite-specific,
  needed since FastAPI can access a connection across threads).
- `SessionLocal` — session factory (`sessionmaker(bind=engine)`).
- `get_db()` — generator dependency function; yields a session, closes it in `finally`.

## app/auth/models.py
- `User` model (SQLAlchemy 2.0 `mapped_column` style)
  - Fields: `id` (PK), `email` (unique, not null), `password_hash` (not null),
    `created_at` (DateTime, timezone-aware, `server_default=func.now()`)

## app/auth/utils.py
- `hash_password(password: str) -> str` — bcrypt-based, salted, tested.
- `verify_password(password: str, hashed_password: str) -> bool` — tested against
  correct and incorrect passwords.
- `create_access_token(user_id: str) -> str` — builds JWT with `sub` + `exp` claims,
  signed with HS256, secret key loaded from `JWT_SECRET_KEY` in `.env` via `os.getenv`.
- `verify_access_token(token: str) -> dict` — decodes JWT, does not catch exceptions
  internally (raises `ExpiredSignatureError` / `InvalidTokenError` to caller).
  Tested: valid token decodes successfully, expired token raises `ExpiredSignatureError`.

## Alembic
- Initialized (`alembic init alembic`), `alembic.ini` points at the SQLite `DATABASE_URL`.
- `env.py` wired to real metadata: imports `Base` and `User` (import needed so `User`
  actually registers itself on `Base.metadata` before autogenerate runs),
  `target_metadata = Base.metadata`.
- First migration generated and applied. Confirmed: `users` table physically exists in
  `ravn.db` with correct columns/constraints. `alembic_version` table present.

---

## app/auth/routes.py
- `router = APIRouter()`, mounted in `main.py` with `prefix="/auth"`.
- `CreateUser` (Pydantic schema, inline in routes.py) — `email`, `password`.
- `POST /auth/signup` — checks for existing email, hashes password via `hash_password()`,
  inserts new `User` row, returns `{id, email}`. Tested via Swagger UI — confirmed
  auto-increment `id` starts at 1, `password_hash` stored as real bcrypt hash (not plaintext).
- `POST /auth/login` — looks up user by email, verifies password via `verify_password()`
  against stored hash, issues JWT via `create_access_token()`. Returns
  `{access_token, token_type: "bearer"}`. Deliberately returns the same generic
  401 ("Invalid email or password") for both "no such user" and "wrong password",
  to avoid leaking which one was wrong. Tested: correct login, wrong password,
  nonexistent email — all confirmed working as expected.

## app/auth/routes.py (update)
- `oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")` — used only to extract
  the token from the `Authorization` header; `/login` itself still accepts JSON
  (`CreateUser` schema), not OAuth2 form data — deliberate choice, kept the API
  JSON-based rather than distorting it to satisfy Swagger's built-in Authorize UI.
- `GET /auth/me` — protected test route. Depends on `oauth2_scheme` to extract the
  token, calls `verify_access_token()`, catches `ExpiredSignatureError` and
  `InvalidTokenError` separately (distinct 401 messages), looks up the user by
  `sub` claim, returns `{id, email}` only (password_hash excluded from response).
  Tested end-to-end via PowerShell `Invoke-RestMethod`: login → capture token →
  call `/me` with `Authorization: Bearer <token>` → correctly returns identified user.

## app/auth/routes.py (update 2)
- `get_current_user` extracted from the `/me` route body into a standalone reusable
  dependency function, so it can be imported and used by `targets/routes.py` (and future
  protected routes) without duplicating the token-decode + user-lookup logic.
- Swapped `OAuth2PasswordBearer` for `HTTPBearer` as the auth scheme. Reason: `/auth/login`
  intentionally accepts JSON, not OAuth2 form data, which meant Swagger's built-in Authorize
  UI (built around `OAuth2PasswordBearer`'s username/password form) couldn't actually
  authenticate. `HTTPBearer` shows a plain token-paste field in Swagger instead, matching how
  tokens are actually issued and used in this API.

---

## app/main.py
- `FastAPI()` app instance, `auth_router` included with `prefix="/auth"`.
- Verified working end-to-end via `/docs` Swagger UI.

## app/main.py (update)
- `targets_router` included with `prefix="/targets"`, alongside the existing `auth_router`.

---

## app/targets/models.py
- `Target` model (SQLAlchemy 2.0 `Mapped[...]` style, matching `User`)
  - Fields: `id` (PK), `user_id` (FK → `users.id`), `name`, `website_url` (both not null),
    `github_url` / `ats_url` / `blog_url` / `web_social_url` (all nullable — any source may
    be missing), `status` (defaults to `"building"`), `created_at` (DateTime, timezone-aware,
    `server_default=func.now()`).

## Alembic (update)
- Second migration generated and applied (`add targets table`). `env.py` updated to also
  import `Target` (needed for autogenerate to detect it, same reason `User` had to be
  imported). First autogenerate attempt produced an empty migration because `Target` wasn't
  yet imported in `env.py`; regenerated after fixing the import and confirmed the migration
  correctly creates the `targets` table with the FK constraint to `users.id`.

---

## app/targets/onboarding.py
- `extract_links(url)` — fetches a single page via `httpx` (10s timeout), returns `[]` on
  request failure or status code >= 400 (no exception raised to caller). Parses HTML with
  BeautifulSoup, extracts every `<a>` tag's `href` + visible text, resolves relative URLs to
  absolute via `urljoin`. Tested against a real company homepage with mixed relative/absolute/
  anchor/mailto links — confirmed correct resolution.
- `discover_candidate_links(homepage_url)` — calls `extract_links` on the homepage plus a
  fixed fallback list (`/about`, `/careers`, `/blog`), merges all results (no dedup by
  design — cost asymmetry favors simplicity over cleanup on free tiers). Each page fetched
  independently; one failing page doesn't stop the others.
- `classify_links(links)` — sends the unfiltered link list to the shared LLM client
  (`app.llm.get_llm_client()`, JSON mode) with a system prompt instructing it to pick the best URL
  per category (`github_url` / `ats_url` / `blog_url` / `web_social_url`) or `null` if none match,
  with explicit "do not guess / never invent a URL" instructions.
- `parse_response(answer_text)` — wraps `json.loads` with a fallback to an all-null dict on
  `JSONDecodeError`, and automatically strips markdown code fences (e.g. ```` ```json ... ``` ````)
  before parsing so wrapped responses don't fail parsing.
- Tested end-to-end: negative case (a company with no GitHub/ATS/blog links anywhere on
  homepage + fallback pages) correctly returned all four fields as `null`, no hallucination.
  Positive case (Stripe) correctly identified real GitHub, careers, blog, and X/Twitter URLs
  from an unfiltered list of candidate links.

## app/targets/onboarding.py (update)
- Added `_BROWSER_HEADERS` with a standard Chrome `User-Agent` to `extract_links`, and enabled
  `follow_redirects=True` on `httpx.get`.
  - Issue fixed: Target sites (e.g. Stripe) issue 307 temporary redirects to country subpaths
    (`/in`) or enforce User-Agent checks, returning 0-byte responses when redirects were unfollowed.
  - Confirmed: With browser headers and redirect following enabled, Stripe extraction jumped from
    0 to 184 resolved links immediately.

---

## app/llm/clients.py & app/llm/__init__.py
- Single shared multi-provider LLM client (`LLMClient`, `get_llm_client()`, `chat_completion`):
  - Provider routing depends on the requested model. Kundali synthesis requests
    `openai/gpt-oss-120b`, which routes to Groq first, then Gemini, then OpenRouter.
  - Gemini uses the configured `GEMINI_MODEL` (default `gemini-3.8-flash`); Groq uses
    `GROQ_MODEL` (default `openai/gpt-oss-120b`). OpenRouter uses `OPENROUTER_MODEL`
    (default `liquid/lfm-2.5-2.6b:free`) and a fallback model list.
  - Requests for Gemini models route to Gemini first; other requests default to OpenRouter
    first, then Gemini and Groq.
  - Gemini uses the REST API and defaults `thinkingConfig` to `{"thinkingBudget": 0}`.
  - Exposes `client.chat.completions.create(...)` and returns unified `LLMResponse` objects
    supporting `.choices[0].message.content`, `.content`, `.text`, `.provider`, and `.model`.
- The documented onboarding verification used OpenRouter successfully. The documented
  fallback verification simulated an OpenRouter failure and succeeded via Gemini.

---

## app/daily/fetchers/
- Isolated fetchers for each external data source type:
  - `app/daily/fetchers/ats.py`:
    - `detect_ats_platform(ats_url)` — detects Greenhouse, Lever, Ashby, or Workable boards from URL.
    - `_extract_board_token(ats_url)` — extracts the company board slug.
    - `fetch_greenhouse_jobs`, `fetch_lever_jobs`, `fetch_ashbyhq_jobs`, `fetch_workable_jobs` —
      queries public ATS board APIs, normalizes listings into `[{title, location, url, posted_at}]`.
    - `get_ats_postings(ats_url)` — single entry point returning the list of active job postings.
  - `app/daily/fetchers/socials.py`:
    - `get_web_social_content(web_social_url)` — fetches public updates / social page via `httpx`
      (10s timeout) and extracts clean body text using `trafilatura`. Filters out short (<50 chars)
      or unextractable pages. Returns `{"url": ..., "content": ...}` or `None`.
  - `app/daily/fetchers/blogs.py`:
    - `discover_feed_url(blog_url)` — tests common feed paths (`/feed`, `/rss`, `/rss.xml`,
      `/atom.xml`, `/feed.xml`), verifying HTTP 200 and XML Content-Type.
    - `get_blog_posts(blog_url, max_posts=15)` — parses RSS/Atom entries via `feedparser`, fetches
      each post URL with `httpx`, extracts body content via `trafilatura`, returns normalized
      `[{title, link, published, content}]`.

---

## app/kundali/builder.py
- `extract_account_name(github_url)` / `get_account_type(name)` — resolves a GitHub URL to
  an account name and branches on whether it's an `Org` or `User` account type via
  `GET /users/{name}`, since orgs and users expose repos differently.
- `list_repos(github_url, limit)` — fetches the account's public repos, capped at `limit`,
  returns `[{"owner": ..., "repo": ..., "pushed_at": ...}, ...]`.
- `get_commit_activity(owner, repo, max_retries=5, wait_seconds=2)` — fetches 52 weeks of
  commit activity from `GET /repos/{owner}/{repo}/stats/commit_activity`. Retries only on
  `202` (GitHub still computing stats), fixed wait between retries; any other non-200 status
  fails immediately without retrying. Returns `None` if the repo never resolves out of `202`
  (e.g. zero-commit repos never get cached), or `[]`/data on `200`. Two distinct failure
  cases logged separately (network error vs. non-200 status vs. exhausted retries) so they're
  distinguishable.
- `get_recent_commits(owner, repo)` — last 45 days of commits via the `since` query param.
- `get_languages(owner, repo)` — byte-count-per-language dict from the repo's `languages`
  endpoint.
- Exercised by the live-endpoint verification script in `tests/test.py` (run via
  `python -m tests.test`); it prints results for inspection and is not an assertion-based
  unit test.

## app/kundali/models.py
- `Kundali` model — `id` (PK), `target_id` (FK → `targets.id`, unique, one-to-one), `tech_stack`
  (JSON), `focus_areas` (JSON, nullable), `cadence_baseline` (JSON), `recent_commits` (JSON),
  `ats_postings` (JSON, nullable), `web_social_status` (JSON, nullable), `blog_status` (JSON, nullable),
  `created_at` (DateTime, timezone-aware, server_default=func.now()).

## Alembic (update 2)
- Migration `b5922e36556c` — merged two divergent migration branches (target-side changes
  had branched independently of the kundali work).
- Migration `bed3128a8df6` — added the `kundali` table. `env.py` updated to import `Kundali`
  so autogenerate detects it. Confirmed: `kundali` table exists in `ravn.db`, schema matches
  the model 1:1, `alembic current` matches the latest migration file on disk (no drift).

## app/llm/clients.py (routing details)
- Provider auto-routing sends `openai/gpt-oss-120b` to Groq, `gemini*` models to Gemini,
  and other models to OpenRouter.
- Fallback order follows the selected provider: Groq → Gemini → OpenRouter, Gemini → Groq →
  OpenRouter, or OpenRouter → Gemini → Groq.
- Internal helper flags are stripped before forwarding calls to provider SDKs.

## app/kundali/synthesis.py
- `_synthesize_focus_areas(tech_stack, cadence_baseline, recent_shifts, ats_postings, web_social, blog)` —
  LLM synthesis pass that derives a comprehensive competitive intelligence dossier from aggregated raw signals:
  - Trims payload to signal-bearing data only: top 8 languages by byte-count, repos sorted by recent commit volume, active ATS job titles, up to 15 blog titles, and a web/social snippet. Blog article excerpts and cadence data are not included in the LLM payload.
  - Calls `chat_completion()` with `model="openai/gpt-oss-120b"`, provider fallback, `response_format={"type": "json_object"}`, `temperature=0.3`, and `max_tokens=1800`.
  - Structured Intelligence Dossier prompt produces:
    - `executive_summary`: 2–3 sentence high-level overview of target trajectory.
    - `strategic_focus_areas`: Array of themes with `theme`, `confidence` (`high`/`medium`/`low`), `signal_evidence` (linking code, hiring, blog, and social signals), and `strategic_implication` (commercial intent).
    - `cross_signal_correlations`: Concrete hypotheses connecting at least two distinct channels (e.g. repos + job reqs).
    - `predictive_outlook`: 3–6 month product or business moves with concrete indicators to monitor.
    - Retains backward-compatible root fields `focus_areas` and `rationale`.
  - Graceful degradation: any LLM failure is caught and logged; returns `None` so the DB write proceeds without crashing the whole build.
- `build_kundali(target_id, github_url, ats_url=None, web_social_url=None, blog_url=None)` —
  orchestrates the Day-0 profile build:
  1. `list_repos(github_url, limit=10)` for the target's repo subset.
  2. Per repo: `get_languages`, `get_commit_activity`, `get_recent_commits`.
  3. Aggregates `tech_stack` by summing byte-counts per language across all repos in the subset.
  4. Aggregates `cadence_baseline` by summing each week's commit total across all repos into a single 52-slot dict keyed by week index.
  5. Builds `recent_shifts` as a list of `{"repo": ..., "recent_commits": count}` entries for repos with any commits in the last 45 days.
  6. Fetches ATS postings via `get_ats_postings(ats_url)`: supports Greenhouse/Lever/Ashby/Workable APIs and automatically falls back to scraping job listing cards directly from company-hosted careers pages.
  7. Fetches web/social updates via `get_web_social_content(web_social_url)` if social URL present.
  8. Fetches recent blog posts via `get_blog_posts(blog_url)`: auto-discovers RSS/Atom feeds and falls back to extracting article cards and full text via `trafilatura` when no RSS feed exists.
  9. **LLM synthesis** — calls `_synthesize_focus_areas()` with the aggregated multi-channel data to derive the structured intelligence dossier.
  10. Idempotent DB upsert: checks for existing `Kundali` row for `target_id`; updates all fields in-place on existing records, or inserts a new record.
  11. Status management: flips `Target.status` from `"building"` &rarr; `"ready"` upon completion, or `"failed"` with rollback if an unhandled error occurs.
- Tested and verified live on Target 5 (`stripe`): successfully generated full Kundali across all channels: `tech_stack` (14 langs), `cadence_baseline` (52 weeks), `recent_commits` (10 repos), `ats_postings` (5 active jobs), `blog_status` (15 cached articles), `web_social_status`, and multi-source synthesized `focus_areas` dossier.

---

## app/targets/routes.py
- `POST /targets/preview` — takes `{website_url}`, runs `discover_candidate_links` →
  `classify_links`, returns the four-field result. No DB write. Protected via
  `Depends(get_current_user)`.
- `POST /targets` (`confirm`) — takes `{name, website_url, github_url, ats_url, blog_url,
  web_social_url}` with optional `?sync=true` query parameter.
  - When `sync=false` (default): creates `Target` row with `status="building"`, enqueues
    `background_tasks.add_task(build_kundali, ...)`, and returns `{id, name, status}` immediately.
  - When `sync=true`: creates target and runs `build_kundali` synchronously, returning the target
    together with the complete generated Kundali profile. Protected via `Depends(get_current_user)`.
- `GET /targets` — lists all targets belonging to `current_user`. Protected via
  `Depends(get_current_user)`.
- `GET /targets/{target_id}` — returns target details and current build status (`building`,
  `ready`, `failed`). Protected via `Depends(get_current_user)`.
- `GET /targets/{target_id}/kundali/raw` — returns purely the uninterpreted empirical signals:
  `tech_stack` language byte counts, 52-week `cadence_baseline`, `recent_commits` activity,
  `ats_postings` job requisitions, `blog_status` articles, and `web_social_status`. Protected via
  `Depends(get_current_user)`.
- `GET /targets/{target_id}/kundali/synthesis` — returns the deep LLM competitive intelligence dossier:
  `executive_summary`, structured `strategic_focus_areas` with cross-signal evidence (code, hiring,
  blog, social) and commercial intent, `cross_signal_correlations` (hypotheses linking channels), and
  `predictive_outlook` (forecasted 3–6 month product moves). Protected via `Depends(get_current_user)`.
- `GET /targets/{target_id}/kundali` — returns the complete unified profile combining raw signals
  with the synthesized intelligence dossier. Protected via `Depends(get_current_user)`.
- `POST /targets/{target_id}/kundali/build` — synchronously builds or refreshes the Kundali
  profile for `target_id` using its saved URLs directly from the database. **Requires zero request body.**
  Protected via `Depends(get_current_user)`.

---

## Daily collection and event feed
- `app/events/models.py` — `Event` stores source identity, title, URL, full content, one-liner,
  event/ingestion timestamps, tags, a baseline flag, and `date_basis` (`source` or `first_observed`). A unique target/source/source-key constraint
  prevents duplicate events. `DailySourceCheckpoint` tracks the last successful collection per source.
- `app/daily/fetchers/github.py` — pages through the target's public repositories in stable
  name order, then fetches commits from recently pushed repositories for the requested Asia/Kolkata
  calendar date (current day or historical catch-up). Pull requests and dependency changes are listed in
  the broader project scope but are not part of the implemented daily event types yet.
- `app/daily/collectors.py` - accepts an explicit collection date (defaults to today in
  Asia/Kolkata); collects dated GitHub/ATS/blog items for that date and current-day web/social
  snapshots; stores full events and per-target/date/source summaries including `undated_items`.
  First current-day ATS/blog snapshots are baselined, later undated listings are marked
  `first_observed`, and past-date runs skip undated items and web/social snapshots. Stored tags are
  fixed source/type labels; semantic product/topic tagging is not implemented. The active Weekly Lead Detector passes selected-week event evidence to an LLM and stores validated, embedded leads.
- `app/events/routes.py` — provides authenticated, target-owner-scoped endpoints:
  `POST /targets/{id}/daily/collect`, `GET /targets/{id}/daily/events` (source, since, limit,
  offset filters; baseline and raw content excluded), `GET /targets/{id}/daily/summaries` (four
  per-source highlights for a date), `GET /targets/{id}/daily/summaries/dates`, and
  `GET /targets/{id}/daily/events/{event_id}` (full detail).
- `app/scheduler/jobs.py` and `app/main.py` - after starting the daily APScheduler job at
  11:59 PM Asia/Kolkata, start catch-up in a background thread for the latest three completed dates
  without a summary row or with all four sources failed per ready target (configurable with
  `RAVN_DAILY_CATCHUP_DAYS`). Catch-up and scheduled runs share a process-local lock. Past-date
  collection cannot rebuild web/social snapshots or undated first-observed items. Scheduler
  deployment remains in-process.
- Alembic migrations `c4f3b2a1d9e0`, `d8e4c1f7a260`, `e91f2a7c4b60`, `f4c91a6d2e80`,
  `c73a9b8e21d4`, and `9a2f6d1c4b80` add events, checkpoints, per-date summaries, historical baseline
  summaries, initial undated snapshot tracking, event date basis, and the undated-item summary count.

## Verification & Test Scripts
- `tests/test.py` — GitHub parsing layer runner covering `extract_account_name`,
  `get_account_type`, `list_repos`, `get_commit_activity`, `get_recent_commits`, `get_languages`.
  Run via `python -m tests.test`.
- `tests/retest.py` — End-to-end database verification script: queries the database for the latest target Kundali profile and prints all empirical signals (`tech_stack`, `cadence_baseline`, `recent_commits`, `ats_postings`, `web_social_status`, `blog_status`) along with the synthesized strategic intelligence themes. Run via `python -m tests.retest`.
- Daily collector `unittest` suites cover Asia/Kolkata parsing and boundaries, blog dates, ATS JSON-LD
  and Greenhouse dates, repeat-run deduplication, baselines, past-date behavior, API output, and
  startup catch-up. Run with:
  `python -m unittest tests.test_daily_dates tests.test_blog_dates tests.test_ats_dates tests.test_daily_collector tests.test_scheduler_catchup -v`.

---

## Remaining Planned Components
The Weekly Lead Detector and baseline Signal Detector, their run/output models, scheduler jobs, and owner-scoped APIs are implemented. The Intelligence Desk Compilation Engine is implemented as a manual draft-generation stage. The Critic, dashboard, PDF export, full target deletion, and full-history reset for same-ID Kundali rebuilds remain planned.
- Intelligence Desk Critic
- PDF export
- Dashboard and full target deletion


## Weekly detector implementation update — 2026-11-09

Milestones M0–M11 are complete. The backend now runs scheduled and manual Monday–Sunday analyses, retrieves same-target history from up to 12 prior weeks using local embeddings and pgvector, sends structured signal proposals to the pinned Groq model without fallback, verifies cited event IDs, computes source evidence scores and spike/trend labels in code, and stores every attempt plus the latest successful target/week result. Owner-scoped weekly result and run-history APIs are implemented. Startup catch-up waits for daily recovery and handles the last closed week. The replay CLI rebuilds historical inputs with per-week cutoffs and uses a fake LLM by default. See WEEKLY_EXPLAINER.md and IMPLEMENTATION_GUIDE.md for the current contract. The LangGraph narrator, dashboard, PDF export, and full target deletion remain planned.

## Final weekly-detector verification — 2026-11-09

The final offline gate passed: 127 tests passed and 2 opt-in tests were skipped. `python -m compileall app scripts` passed, a fresh temporary SQLite database upgraded to head and downgraded to base, and the active Supabase database was confirmed at Alembic head `f9c2a1d7e604`; `alembic upgrade head` was a no-op. The Supabase PostgreSQL smoke test passed for pgvector, event collection/read APIs, vector ordering, and weekly storage.

A Stripe target 5 / week 2026-11-02 end-to-end PostgreSQL smoke using the fake LLM and temporary deterministic vectors assembled 53 current-week events and an 11,506-token estimated input, then returned `no_signals`. Its test-only embeddings, result, and attempt rows were removed. A real embedding run could not execute in this Windows environment: after installing the pinned `sentence-transformers==6.2.0` dependency, Windows Application Control blocked PyTorch `shm.dll` with `WinError 4551`. No live Groq request was made. The active Supabase database was not emptied for a fresh migration test; its complete migration history had already been applied there during M1–M10 and the current-head upgrade check passed.

## Hosted embedding schema and diagnostics update — 2026-11-11

The embedding runtime uses the hosted Voyage API; it does not download or load a local embedding model. The `ab12cd34ef56` Alembic migration changes the PostgreSQL vector column from 384 to 256 dimensions and clears only incompatible derived vectors. PostgreSQL embedding jobs now check the column dimension before making a hosted request, return an actionable schema error when the migration is missing, and mark this configuration failure as non-retryable for weekly analysis. A subsequent provider failure exposed an incorrect masked Authorization header; the client now uses the configured credential and reports sanitized provider status details. Authentication failures are non-retryable; rate-limit, server, and network failures remain retryable. Non-finite vectors are rejected before storage. The full offline suite passed (173 tests; 2 opt-in tests skipped). No live Voyage call or production-database migration was performed as part of this update.

## Weekly Lead Detector baseline — 2026-11-14

The active weekly endpoint and scheduler now use the simplified lead pipeline: select non-baseline events by `collection_date` for the exact Monday–Sunday week, call the configured LLM even for an empty week, validate lead citations against the selected input, embed title/description only, and store dated vectors in the new `weekly_lead_runs` and `weekly_leads` tables. Empty weeks store `leads: null` without vectors. Failed attempts preserve the prior current lead set; successful reruns supersede it. The schedule is Monday 02:00 Asia/Kolkata with one retry. Daily collection and event embeddings are unchanged.

The full offline suite passed (175 passed, 2 skipped). The complete Alembic chain, including the additive lead-storage migration, upgraded successfully against a temporary SQLite database. Focused tests cover exact week boundaries, baseline exclusion, empty weeks, citations, vectors, rerun safety, ownership, and scheduling. No hosted LLM, Voyage API, or live database call was made.

## Signal Detector baseline — 2026-11-14

Implemented the separate Signal Detector over the current Kundali, current-week weekly leads, and top-three similar leads per current lead from the preceding 12 weeks. PostgreSQL uses pgvector cosine distance; SQLite tests use cosine ranking. Retrieved history is deduplicated and recent weeks are prioritized when enforcing the conservative 49,000-byte input bound. Current leads and Kundali are never trimmed; empty current weeks still call the LLM.

Signal responses validate allowed types, qualitative confidence/rationale, and current/historical lead IDs. Historical-pattern types require historical citations. Signal attempts and outputs are stored separately in `signal_detection_runs` and `detected_signals`, with failed-run preservation and successful-run supersession. Added the Monday 04:00 IST schedule, bounded 30-minute handoff checks, one first-attempt weekly retry, and owner-scoped manual/read APIs.

Final offline verification passed: 190 tests passed, 2 opt-in tests skipped, and 27 subtests passed. The full Alembic chain upgraded to head on in-memory SQLite. Pylance reported no diagnostics in the changed Python modules, and `git diff --check` passed. No live LLM, Voyage, or production database calls were made.

## Title-free weekly leads and output prioritization — 2026-11-15

The active Weekly Lead Detector now returns leads as descriptions plus source-event IDs, with no separate title. Lead descriptions alone are embedded and supplied to the Signal Detector. The system prompt prioritizes business-significant leads and asks the configured model to return fewer complete items rather than truncate when output tokens are limited; this remains best-effort. Migration `c72f8a0b91de` drops the persisted `weekly_leads.title` column, and `e36bbec8d214` merges the weekly-lead and signal-storage Alembic heads. The migration has not been applied to a live database. Full offline verification passed: 198 tests passed, 2 skipped, and 29 subtests passed.

## Intelligence Desk design update — 2026-11-30

Company Scout and Ecosystem Researcher remain separately triggered and unchanged. The planned Compilation Engine will receive their stored outputs and the matching Signal Detector output for the same target/week. Python will retrieve the exact runs, attach run/coverage metadata, and provide application-assigned evidence references; it will not semantically interpret or rewrite the Scout/Ecosystem outputs.

The Compilation Engine is one LLM-powered editorial stage with no research tools. It will aggregate, correlate, deduplicate, prioritize, contextualize, and write independent stories. Its proposed output has a weekly overview, prioritized stories, and coverage gaps; the exact story schema remains open. Output recovery belongs at this boundary: retain the raw model response, attempt recovery of malformed structured output, and avoid discarding usable stories for minor format/reference errors.

A separate Critic is planned to review the compilation draft against its evidence index. Neither stage is implemented, and neither publishes directly. The earlier single Research Analyst / LangGraph narrator concept is superseded by this design. Instagram and X are excluded from Company Scout; its current sources are the target website and YouTube.

## Compilation Engine implementation — 2026-11-30

Implemented the manual Compilation Engine using the agreed design. `POST /api/targets/{target_id}/intelligence/compilation/run` accepts a Monday week and selected Company Scout, Ecosystem Researcher, and Signal Detector run IDs. Python verifies ownership-by-target and week alignment, assembles the saved outputs and evidence index, and allows partial input when at least one selected source is usable. One Gemini 4 Hydrogen call uses `GEMINI_API_KEY_02` and Pydantic structured output. Malformed output is passed through `json-repair`; unknown evidence references are kept and reported as warnings. The run stores its raw model text, output, coverage, input IDs, and evidence index. A draft is saved to the existing `intelligence_briefings` table, while published rows are left unchanged. No migration was needed. The Critic, scheduled compilation, and publication workflow remain unimplemented. Tests were not run for this implementation.

## Combined Company Scout and Ecosystem run — 2026-11-30

Restored the single Intelligence Desk trigger at `POST /api/targets/{target_id}/intelligence/run`. It creates one `intelligence_runs` row; Company Scout and Ecosystem Researcher keep separate statuses/results nested under that shared run ID and are both attempted even if one fails. The existing GET run endpoint retrieves both. Compilation now takes that shared `intelligence_run_id` and an optional matching Signal Detector run ID, using the reporting week stored on the shared run. Removed the two separate agent POST routes. No migration was needed. Advanced the active PostgreSQL run sequence so the next inserted run uses ID 17; subsequent IDs increment normally. Tests were not run for this change.

## Separate Compilation Engine result endpoint - 2026-12-07

Added `GET /api/targets/{target_id}/intelligence/compilation/runs/{run_id}` for compilation attempts. It returns queued/running/succeeded/failed status and the draft or error, along with input run IDs and available execution details. `GET /api/targets/{target_id}/intelligence/runs/{run_id}` now serves combined Company Scout and Ecosystem Researcher runs only. Both endpoints use the existing `intelligence_runs` table; no migration was needed. Tests were not run for this change.

## Compilation model fallback - 2026-12-08

Changed the Compilation Engine model order to `gemini-3.8-flash`, then `gemini-3.5-flash-lite` if the first call fails. Both calls retain the existing Gemini API key and structured-output schema. Tests were not run for this change.

## OpenRouter Nemotron compilation test - 2026-12-08

Switched the Compilation Engine test client to OpenRouter's `nvidia/nemotron-3-ultra-550b-a55b:free` model using `OPENROUTER_API_KEY`. The provider connection was smoke-tested with synthetic content and returned JSON. The saved target compilation context has not yet been sent or run through this provider.
