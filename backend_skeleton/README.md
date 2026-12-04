# CHA-BAGAN OPS AI

An incident commander for a fictional fintech, Kolapata Pay. It measures the SLO burn, finds the config change that caused it, decides whether a rollback is safe, acts only when it is, verifies the recovery, and leaves closing to a human. All data is synthetic; config changes are simulated and no real cluster is touched.

## Architecture

```
Browser (Next.js /incidents)  --X-User header-->  FastAPI
   role check (rbac.py)  ->  routes (validation, lifecycle)  ->  logic + agent modules
                                                   |                  |
                                              SQLite core.db     fixtures A-H (JSON)
                                                                       +  Anthropic API (evidence reading only)
```

- `backend/app/core`: `rbac.py` + `permissions.json` (roles), `routes.py` (endpoints, lifecycle), `logic.py` (analysis, safety chain), `store.py` (SQLite, seeding).
- `backend/app/agent`: `indicator.py` (SLI from request rows **and** metric series), `ladder.py` (burn-rate windows), `suspects.py`, `ai_reasoner.py` (the model), `collect.py`, `notify.py`.
- `backend/otel/collector.yaml`: the OpenTelemetry Collector pipeline (config only; the Collector is not run here).
- `frontend/app/incidents/page.js`: the single dashboard. Timestamps are stored in UTC and shown in UTC+6.

## Roles and permissions

Demo accounts are chosen with the `X-User` header (the dropdown in the UI). Real identity is out of scope.

| Role | `X-User` | Can do |
|---|---|---|
| SRE | `sre-demo` | view, analyse, confirm cause, edit severity, plan, reject/escalate, execute, verify, notify, correct AI, **close**, **reopen** |
| Platform engineer | `platform-demo` | same as SRE except close/reopen, plus **approve config rollbacks**, reset demo, manage collector |
| Service owner | `owner-demo` | view, accept/reject an attribution, correct AI |
| Manager | `manager-demo` | view, error budget |
| Agent | `auto-agent` | analyse, plan, execute, verify, notify. Cannot confirm cause, approve or close |

## Endpoints

| Area | Endpoints |
|---|---|
| Read | `GET /services /slo /observations /incidents /incidents/{id} /revisions /history/{id} /budget /collector/status`, `/incidents/{id}/indicator`, `/incidents/{id}/suspects` |
| Agent | `POST /incidents/{id}/analysis`, `/narrative`, `/ai-analysis`, `/ai-corrections`, `/attribution/accept`, `/notifications` |
| Decide | `POST /incidents/{id}/attribution`, `/plans`, `/approvals`; `PATCH /incidents/{id}` |
| Act | `POST /incidents/{id}/actions`, `/verification` |
| Human | `POST /incidents/{id}/closure`, `/reopen` |
| Demo | `POST /admin/reset`, `/collector/outage`, `/collector/recover`, `/collector/ingest/{scenario}` |

Errors are always `{"error","message","detail"}`.

| Status | Meaning |
|---|---|
| 422 | invalid input (`INVALID_INPUT`) |
| 404 | unknown record (`NOT_FOUND`); a valid one is never substituted |
| 403 | role lacks permission (`FORBIDDEN`) |
| 409 | `RECENT_HUMAN_CHANGE`, `APPROVAL_REQUIRED`, `SELFHEAL_CONFLICT`, `INVALID_TRANSITION` (wrong status), `VERIFICATION_REQUIRED` |
| 200 | idempotent replay: original outcome returned, `action_replayed` recorded |
| 503 | `AI_UNAVAILABLE`; input preserved, rule-based flow continues |

Order of checks on `/actions`: fields (422), identifiers (404), idempotency (replay), permission (403), approval (409), state (409).

## Lifecycle

| From | To |
|---|---|
| DETECTED | ATTRIBUTING |
| ATTRIBUTING | ATTRIBUTED (needs a ruled-out alternative), NEEDS_REVIEW |
| ATTRIBUTED | PLANNING |
| PLANNING | AWAITING_APPROVAL, EXECUTING, ESCALATED |
| AWAITING_APPROVAL | EXECUTING (approved), NEEDS_REVIEW (rejected), ESCALATED |
| EXECUTING | VERIFYING |
| VERIFYING | RESOLVED (needs recorded verification and a human closure), PLANNING (not recovered), ESCALATED |
| ESCALATED | PLANNING (a human resumes) |
| NEEDS_REVIEW | ATTRIBUTING |
| RESOLVED | ATTRIBUTING (reopen, reason required; every earlier closure is kept in `closure_history`) |

A generated attribution is not a confirmed cause, and an executed action is not a confirmed recovery: they are separate steps.

## Safety guards (rules decide, never the model)

1. **Self-heal conflict:** a GitOps controller would revert the change in 30 seconds, so the platform escalates (scenario G).
2. **Recent human change:** an identified human changed it in the last 30 minutes, so the platform proposes and waits for a platform engineer (A, F).
3. **Emergency pattern:** commit message prefixed `EMERGENCY-` also needs approval.
4. Otherwise only idempotent, reversible actions run unapproved (E: restart one crashed pod).
5. Recovery failing twice escalates; it never loops (H).

## AI

- **Model and service:** the Anthropic API, model name from `AI_MODEL` (default `claude-sonnet-5-5`); key from `ANTHROPIC_API_KEY`.
- **In:** the logs, trace spans, metrics and config changes of one incident window. **Out:** a failure mode per log line, intent and a support label (`supported/weak/unclear/contradicted`) per config change, the originating service on the trace, a causal narrative, and a list of unknowns. No percentages.
- **Where rules decide instead:** severity, the safety chain, lifecycle, approvals and owner lookup. The model only moves a suspect's score; the same 50-point bar decides if a cause is proposed.
- **Guards:** any ID the model cites that is not in the evidence is dropped and reported. If the model cannot interpret the evidence, the input is kept and the incident goes to NEEDS_REVIEW. If the API is down the run is stored as `unavailable` with its input and the rule-based flow continues (the UI shows "AI unavailable"). Operators can correct the AI; the original and the correction are both kept.
- **Limitation:** *not yet observed in a live run.* By construction the model sees only the five-minute fixture window, so it cannot know about earlier history, and the citation check proves an ID exists, not that the reasoning is true. Both are handled by showing the unknowns and requiring a human to accept the cause. Replace this paragraph with a real observation after a live run before the demo.

## Run

```bash
# backend (Windows: venv\Scripts\activate)
cd backend
python -m venv venv && venv\Scripts\pip install -r requirements.txt
# create backend/.env with ANTHROPIC_API_KEY (optional AI_MODEL, FRONTEND_URL); never commit it
venv\Scripts\python -m uvicorn app.main:app --reload --port 8000

# frontend
cd frontend
npm install
npm run dev            # http://localhost:3000/incidents  (NEXT_PUBLIC_API_URL defaults to http://localhost:8000)

# tests
cd backend && venv\Scripts\python -m pytest
```

**Reset the demo:** the "Reset demo" button (platform engineer), or `POST /admin/reset` with `X-User: platform-demo`, or delete `backend/core.db`.

## Three-minute demo

1. **0:00** Open `/incidents`, pick scenario **A**. Say: payments-api shows 14% errors, but it is the victim; ledger-service is fine.
2. **0:30** As agent, Run analysis. Show the burn rate (142x, from rows and metric series, both agree), the exclusions, the SEV-1, and the cause: `DestinationRule/ledger-service maxConnections 200 → 20`, commit, evidence IDs, and the ruled-out `fx-rates-cache`. Open the AI panel: narrative, unknowns, evidence links.
3. **1:15** Switch to SRE, Accept cause, Create plan. The warning: farhana.akter changed it minutes ago, so the platform proposes and waits. Try Approve as SRE: refused (403). Switch to platform engineer, check the proof panel, Approve.
4. **2:00** Execute, Verify, then Close as SRE. Show the timeline in UTC+6 and the budget consumed.
5. **2:15** Pick scenario **G**. Run analysis, accept, plan: ESCALATED, because a self-heal controller would revert the fix in 30 seconds. "The agent knew when not to act."
6. **2:45** Inject the 90-second collector outage: the DEGRADED banner appears. Recover. Done.
