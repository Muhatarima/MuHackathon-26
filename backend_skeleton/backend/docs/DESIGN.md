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
