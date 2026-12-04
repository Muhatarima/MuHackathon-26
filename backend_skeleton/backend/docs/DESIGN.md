# System design

Every request goes through three steps: the role check, then the route (validation and lifecycle update), then the logic and agent code. Clerk login is not wired in yet; the `X-User` header stands in for it.

## Roles (from `app/core/permissions.json`)

| Role | Demo user | Can do |
|---|---|---|
| SRE | `sre-demo` | View, run analysis, confirm cause, edit severity, create plan, reject or escalate (cannot approve), execute, verify, notify, **close** |
| Platform engineer | `platform-demo` | Same as the SRE, plus **approve config rollbacks** and reset the demo. Cannot close |
| Service owner | `owner-demo` | View and confirm attribution |
| Manager | `manager-demo` | View only |
| Agent | `auto-agent` | View, run analysis, notify, create plan, execute, verify. Cannot confirm cause, approve or close |

Only the platform engineer can approve a rollback. Only the SRE can close an incident.

## Endpoints by layer

- **Read:** `/incidents`, `/incidents/{id}`, `/services`, `/slo`, `/revisions`, `/history/{id}`, `/observations`, `/incidents/{id}/indicator`, `/incidents/{id}/suspects`
- **Agent steps:** `/analysis`, `/attribution/accept`, `/notifications`
- **Decisions:** `/attribution`, `/plans`, `/approvals`
- **Action:** `/actions`, `/verification`
- **Human close:** `/closure`
- **Demo only:** `/admin/reset`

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

## Demo talking points

**Kubernetes.** Software that runs and restarts containers across many machines. We only use a few ideas: a Pod is one running copy of a service, and CrashLoopBackOff means a pod keeps crashing and restarting (scenario E). We simulate the cluster; we don't run real Kubernetes.

**SRE.** Keeping a service reliable with numbers, not guesses: the SLO (the promise), the error budget (allowed failures) and the burn rate (how fast the budget is being spent). Our agent does the first-responder work of an SRE.

**Agent.** A program that observes, decides, acts and checks its own result. Ours measures the SLO burn, finds the suspect change, decides whether the action is safe, fixes it, verifies, and leaves closing to a human. It acts on its own only when the action is safe; otherwise it asks a human.
- Not an RL agent: it is rule-based with guard checks, because incident response needs predictable, explainable decisions.
- Not an LLM agent on the critical path: the decisions are deterministic code (`app/core/logic.py`).
- Note: "on its own" describes the intended flow. The `execute` permission is not agent-only; SRE and platform engineers can also run `/actions`.

**Architecture in 20 seconds.** A browser page calls a FastAPI backend. Each request goes through a role check, then routes, then the logic and agent modules. State lives in SQLite and scenarios come from fixture files. The layers are separate, so the fake cluster can be swapped for a real one.

**Why humans stay in the loop.**
- A person changed the config less than 30 minutes ago, so we ask first.
- A self-heal controller would undo our fix, so we escalate (scenario G).
- Only a platform engineer approves a config rollback, and only an SRE closes an incident.
