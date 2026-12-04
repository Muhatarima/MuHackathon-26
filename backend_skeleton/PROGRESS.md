# PROGRESS (Part II). Tick = built and tested. [PARTIAL] says what is missing. [ ] = not started.

Tests: `cd backend && venv\Scripts\python -m pytest` (all passing at the last commit).

## Phase 1: errata and Part I closeout
- [x] Corrected fixture set `fixtures/corrected/` (seeded generator `make_corrected.py`); app reads it by `FIXTURE_SET` (default `corrected`). Reading used is stated in the generator header and `docs/DESIGN.md`.
- [x] 1 canary case 4,242 + 18 of 25,758 = 4,260 of 30,000, edge burn 0.7x
- [x] 2 `cx_overflow` first, `rq_pending_overflow` counts the 503s (flag UO); both fields (`maxConnections`, `http1MaxPendingRequests`) modelled as sibling changes of one commit
- [x] 3 retry case 3,600 / 32,400 = 11.1%
- [x] 4, 5 `long_window_assumption` shown in the UI; short window ANDed with the long one
- [PARTIAL] 6 mesh flags classified (UO, UC, UT, UH, URX, UF, RL). Not modelled: per-caller-pod pool enforcement and "scaling 6 to 12 reduces errors", `upstream_cx_pool_overflow` as a separate breaker
- [PARTIAL] 7 text access log with RESPONSE_FLAGS parsed, evidence-unavailable on gaps and sampling. Not modelled: CLIENT vs SERVER span, missing server span as evidence, `RL` span tag
- [PARTIAL] 8 canary health and shed rate reported. Not modelled: GitOps flap with growing backoff
- [x] 9 commit, merge, sync times recorded separately; sync precedes the window
- [PARTIAL] 10 label normalisation done. Not done: burn tiers 3-4 labelled "ticket" in the UI; Argo CD vs Flux difference
- [x] 11 Part I closeout (AI endpoints, both indicator paths, all history events, error behaviour, reopen, role screens, UTC+6, README)

## Phase 2: hexagonal architecture
- [x] `app/domain` pure; `app/adapters`; ports as Protocols
- [PARTIAL] adapters per port: fixture adapters for all; live Prometheus/Loki/Tempo adapters written but **never run against a stack**; reasoning rules + LLM + fault done; Git PR remediation adapter not built
- [x] swap by configuration (`config/adapters.yaml`, `ADAPTER_<PORT>`), proven by a test
- [x] architecture test (`tests/test_architecture.py`)
- [PARTIAL] contract tests per port: exercised through the agent tests on fixture adapters; no shared contract suite run against live adapters
- [PARTIAL] refactor: lifecycle table, SLO arithmetic, safety gate now delegate to the domain; `core/logic.py` and `routes.py` still hold Part I logic

## Phase 3: patterns
- [x] 1 Pipes and Filters (`domain/pipeline.py`, eight stages, any stage can stop with a reason)
- [PARTIAL] 2 Strategy + Specification: exclusions explain themselves; ladder/assumption by config. Not done: Occurrences vs Timeslices budgeting, autonomy-level strategy
- [x] 3 Chain of Responsibility in the exact order (`domain/safety.py`), one test per guard
- [PARTIAL] 4 State: `domain/lifecycle.State` is immutable and cannot make an invalid move; the HTTP routes still check the same table rather than use the class
- [PARTIAL] 5 Command + Saga: `domain/saga.py` with reverse compensation, tested; not wired to a real remediation (no Git PR adapter)
- [x] 6 Transactional outbox + separate worker (`python -m app.worker`)
- [PARTIAL] 7 Event sourcing: trajectories are an append-only stream and replay is tested. Incident state is still a mutable row; no read-model projections
- [x] 8 Anti-corruption layer (`domain/acl.py`: labels, access logs; guardrails parse model text)
- [PARTIAL] 9 Circuit breaker on the LLM adapter with fallback to rules (tested). Bulkhead and retry budget exist in the domain and are tested but are not wired to adapters
- [PARTIAL] 10 EventBus used by the pipeline (tested). UI, audit and notifier are not subscribed in the running app

## Phase 4: bounded agent (R15, R16)
- [x] typed tools, trajectory events with digests, guardrail decisions, duration and tokens
- [x] autonomy L0-L3 with the stated semantics for the agent's own tools; kill switch drops to L0 (checked every step)
- [PARTIAL] autonomy is global, not per incident. In the HTTP plan flow Part I behaviour is kept (allowlisted idempotent actions auto-run unless L0); L1/L2/L3 differ only for the agent's own `execute_action`
- [x] checkpoints recorded: confirm/correct attribution, approve/reject, plan edit stored as a correction, takeover/release, lower autonomy, kill switch, close
- [ ] approval request timeout that escalates
- [x] guardrails: input (injection), tool, output, policy, budget, loop (see ADR 2)
- [x] UI: trajectory replay, autonomy selector, kill switch, plan editor

## Phase 5: Collector (R7, R9) [ ] mostly not started
- [PARTIAL] `otel/collector.yaml` and a degraded-mode model with idempotent ingest keys (simulated by API). No Collector, Prometheus, Loki, Tempo, load generator or fault injection runs.

## Phase 6: Observe (R8) [ ] not started
Availability and latency SLIs from metrics exist (used by scenarios N, O). Not built: 72h evaluator, four tiers over counters, counter resets, scrape-gap no-data alert, per-merchant SLI (M-1007), low-traffic guard, budgeting methods, OpenSLO/Prometheus export.

## Phase 7: Attribute (R10)
- [x] classify by flag x reporter; four change sources normalised; ranking by mechanism; every source searched is listed; innocent recent commits ruled out with a reason; author vs bot vs service account; latent changes
- [ ] variants: stats missing, HTTP/2, ambient waypoint, partial vs full ejection; emergency change-record ID is carried but not enforced

## Phase 8: Git PR remediation saga (R11) [ ] not built (saga domain only; see ADR 3)

## Phase 9: two instances behind a load balancer (R17)
- [x] `/healthz`, `/readyz` (DB, telemetry, LLM breaker), `X-Instance` header, WAL SQLite on a shared volume, worker as a separate process, HAProxy with active checks, `infra/docker-compose.yml`
- [x] test: two processes on one database replay an action exactly once; readiness goes 503 when the DB is down
- [x] Verified by running `docker compose -f infra/docker-compose.yml up --build` (2026-12-05): requests alternate between api-1 and api-2; state is shared (18 unique incidents, no seeding race); `docker compose stop api1` mid-incident: every later request is served by api-2; the replayed action returns the original outcome with `replayed: true` and the outbox row for its key is dispatched once by the worker.
- [PARTIAL] hung (not stopped) instance, tested with `docker pause`: **one request sent to it before the active check noticed it hung and failed** (client timeout); after about 4 s (`inter 2s fall 2`) HAProxy stopped routing to it and all later requests succeeded on api-1; after unpausing it rejoined. So failover for a hang is not seamless.
- [x] a bug found only by running it: the first image failed `/readyz` (unpinned dependencies resolved to a FastAPI/OpenTelemetry mismatch), fixed by `backend/requirements.lock`, which the Dockerfile installs.
- [PARTIAL] UI shows "Served by: <instance>" in the controls bar; there is no separate status panel

## Phase 10: meta observability (R13) [ ] not started

## Phase 11: Verify and Learn
- [x] Verify: cause removed and symptom resolved recorded separately with a hold period; metastable retry storm gets one held load-shedding step, then escalation, never a loop (scenario M, tested through the API)
- [PARTIAL] Learn: a `lesson_recorded` event on closure (suggestion only). Not built: calibration metrics, post-incident review, reuse of operator corrections, before/after proof

## Phase 12: scenarios I-R
- [x] seeded generators, fixtures, variants for two more seeds, `llm-faults.json`; ground truth only in tests; all ten decided from data and tested on three seeds; tabs appear automatically in the UI

## Phase 13
- [x] tests: architecture, patterns, guardrails, scenarios I-R (3 seeds), agent API
- [ ] chaos test killing worker, Collector and LLM adapter mid-incident
- [x] five ADRs, C4 diagrams (`backend/docs/`), README, DESIGN, `.gitignore`
- [ ] 3-minute demo script updated for Q/R and the instance kill (README has the A/G script)

## ASSUMPTIONs
- `ASSUMPTION:` Sections 4.1, 7, 8, 9, 10, 14B and R16 text were not available. Implemented the reading in the Part II prompt: the lifecycle and 13 history events from Part I, the eight-stage chain, the three meta alerts as listed (not built).
- `ASSUMPTION:` the corrected window is 02:05-02:10 so the 02:01 commit, 02:02 merge and 02:03:30 sync precede the first error.
- `ASSUMPTION:` an alert storm is grouped by the deepest unhealthy dependency shared by the alerting services in the declared graph.
- `ASSUMPTION:` an application error is counted once, at the reporter that is the destination; the other reporter's line confirms it is not a mesh error.
- `ASSUMPTION:` the Part II prompt says the existing reasoning adapter used Gemini; this repository uses the Anthropic API (`ANTHROPIC_API_KEY`, `AI_MODEL`). No Gemini adapter was written.
- `ASSUMPTION:` latency SLI is "fraction under 500 ms" with a 99% objective.
