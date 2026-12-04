# System design

Every request goes through three steps: the role check, then the route (validation and lifecycle update), then the logic and agent code. Clerk login is not wired in yet; the `X-User` header stands in for it.

## Roles (from `app/core/permissions.json`)

| Role | Demo user | Can do |
|---|---|---|
| SRE | `sre-demo` | View, run analysis, confirm cause, edit severity, create plan, reject or escalate (cannot approve), execute, verify, notify, correct AI, **close**, **reopen** |
| Platform engineer | `platform-demo` | Same as the SRE, plus **approve config rollbacks** and reset the demo. Cannot close |
| Service owner | `owner-demo` | View and confirm attribution |
| Manager | `manager-demo` | View only |
| Agent | `auto-agent` | View, run analysis, notify, create plan, execute, verify. Cannot confirm cause, approve or close |

Only the platform engineer can approve a rollback. Only the SRE can close an incident.

## Endpoints by layer

- **Read:** `/incidents`, `/incidents/{id}`, `/services`, `/slo`, `/revisions`, `/history/{id}`, `/observations`, `/incidents/{id}/indicator`, `/incidents/{id}/suspects`, `/budget` (manager view), `/collector/status`
- **Agent steps:** `/analysis`, `/narrative`, `/ai-analysis` (GET latest, POST retry), `/ai-corrections`, `/attribution/accept`, `/notifications`
- **Collect stage:** `/collector/ingest/{scenario}`, `/collector/outage`, `/collector/recover`
- **Decisions:** `/attribution`, `/plans`, `/approvals`
- **Action:** `/actions`, `/verification`
- **Human close:** `/closure`, `/reopen` (RESOLVED back to ATTRIBUTING, reason required, every earlier closure kept in `closure_history`)
- **Demo only:** `/admin/reset`

## Lifecycle, guards and errors

The full lifecycle table, safety guards, error codes and the three-minute demo script are in the root `README.md`. The three 409s a caller must tell apart are `RECENT_HUMAN_CHANGE`, `APPROVAL_REQUIRED` (plus `SELFHEAL_CONFLICT`) and `INVALID_TRANSITION`; closing without verification is `VERIFICATION_REQUIRED`. Invalid input (422) uses the same `{error, message, detail}` body. A repeated verification returns the original result and logs `action_replayed` instead of a second `recovery_verified`.

## Order of checks

`/actions`: fields valid (422), IDs exist (404), duplicate idempotency key replays the old result, role allowed (403), approval granted (409), lifecycle state correct (409).
Other writes check the role first, then that the incident exists, then the lifecycle state. `/approvals` checks that the incident and plan exist before the role.

## UI block to endpoint

| Block | Endpoint |
|---|---|
| Scenario tabs A-H | `GET /incidents` |
| Severity, error rate, burn rate | `GET /incidents/{id}` (`error_rate` and `burn_rate` are always present, measured live before analysis) |
| Suspected cause with evidence | `POST /analysis`, then `POST /attribution/accept` |
| Plan, warning, Approve/Reject | `POST /plans`, then `POST /approvals` |
| Timeline | `history` in `GET /incidents/{id}` |

## Indicator, windows and assumptions

- **Two paths, same answer.** `agent/indicator.py` computes the indicator from request rows and, separately, from metric series (`indicator_from_metrics`). The incident detail shows both and says whether they agree. All eight scenarios agree (tested).
- **Window and rate** come from each fixture's `window` block (5 minutes, 100 req/s, 30,000 requests), not constants.
- **Long window assumption.** A five-minute fixture has no 1-hour window. `slo_config.json` sets `long_window_assumption: "sustained"`: the failure is assumed to have lasted the whole long window. Setting it to anything else makes the long window dilute the burn with clean traffic (a clean prior 55 minutes gives about 11.8x for scenario A).
- **Reported beside the headline number:** canary health (failed / requests) and mesh shed rate, since both are excluded from the indicator.
- **Time.** The API stores UTC; the UI shows UTC+6. Fixture timestamps carry their own offset.

## AI disclosure (for judges)

- **Model:** `AI_MODEL` in settings (default `claude-sonnet-5-5`) through the Anthropic API.
- **In:** logs, trace spans, metrics and recent config diffs for one incident window. **Out:** per-log failure mode, per-change intent and a three-way support label, the originating service on the trace, a narrative, and a list of unknowns.
- **Model does:** log-to-failure-mode mapping, diff intent, trace correlation, narrative.
- **Rules decide:** severity, the safety chain, lifecycle, approvals. The model only moves a suspect's score; the same 50-point bar decides whether a cause is proposed.
- **Guards:** cited IDs not in the fixture are dropped and reported. No probabilities are shown. If the model is unsure the run is marked `needs_manual_review`; if the API is down the run is stored as `unavailable` with its input and the rule-based flow continues. Operators can record a correction beside the original.
- **Limitation:** not yet observed in a live run, so none is claimed as observed. By construction the model sees only the five-minute window and the citation check proves an ID exists, not that the reasoning is true; the UI shows unknowns and a human accepts the cause. Replace with a real observation after a live run.
- A model that cannot interpret the evidence sets the incident to NEEDS_REVIEW with the input kept; the operator resumes with `PATCH status=ATTRIBUTING`.

## Collect and Learn stages (Part II)

- `otel/collector.yaml` is the Collector pipeline: OTLP and Prometheus receivers, memory limiter, batch, resource and tail sampling (keeps error and slow traces) into one backend per signal. The Collector itself is **not run** by this repo.
- `agent/collect.py` models its delivery contract. Records are keyed by (signal, id, window) so redelivery is not double-counted. During an injected outage the platform shows a labelled DEGRADED banner and buffers instead of storing; on recovery the buffer is replayed and duplicates are ignored (tested).
- **Learn:** closing an incident records a `lesson_recorded` event. It is a suggestion only; no rule is changed automatically.
- Each incident shows its position in the eight stages: Collect, Observe, Correlate, Attribute, Decide, Remediate, Verify, Learn.

## Not done

- Part II was out of scope for this pass. The Collector config, degraded-mode model and Learn event above were built earlier and are kept; nothing beyond them was started.
- Commit, merge and sync times are not recorded separately; fixtures only carry the commit time.
- No real OpenTelemetry Collector or backends are running. Scenarios I to R and requirements R8 to R17 are untouched because those pages have not been read.
- No duplicate/recurrence linking between incidents.

## Demo talking points

**Kubernetes.** Software that runs and restarts containers across many machines. We only use a few ideas: a Pod is one running copy of a service, and CrashLoopBackOff means a pod keeps crashing and restarting (scenario E). We simulate the cluster; we don't run real Kubernetes.

**SRE.** Keeping a service reliable with numbers, not guesses: the SLO (the promise), the error budget (allowed failures) and the burn rate (how fast the budget is being spent). Our agent does the first-responder work of an SRE.

**Agent.** A program that observes, decides, acts and checks its own result. Ours measures the SLO burn, finds the suspect change, decides whether the action is safe, fixes it, verifies, and leaves closing to a human. It acts on its own only when the action is safe; otherwise it asks a human.
- Not an RL agent: it is rule-based with guard checks, because incident response needs predictable, explainable decisions.
- The model reads evidence but rules decide (see "AI disclosure" below). Severity, the safety chain, lifecycle moves, owner lookup and approvals are deterministic code (`app/core/logic.py`).
- Note: "on its own" describes the intended flow. The `execute` permission is not agent-only; SRE and platform engineers can also run `/actions`.

**Architecture in 20 seconds.** A browser page calls a FastAPI backend. Each request goes through a role check, then routes, then the logic and agent modules. State lives in SQLite and scenarios come from fixture files. The layers are separate, so the fake cluster can be swapped for a real one.

**Why humans stay in the loop.**
- A person changed the config less than 30 minutes ago, so we ask first.
- A self-heal controller would undo our fix, so we escalate (scenario G).
- Only a platform engineer approves a config rollback, and only an SRE closes an incident.
