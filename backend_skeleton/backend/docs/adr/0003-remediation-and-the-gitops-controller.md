# ADR 3: How remediation avoids fighting the GitOps controller

**Status:** accepted for the safety gate; **the Git pull-request adapter is not built** (see PROGRESS.md, Phase 8).

**Context.** If a controller with self-heal owns the repository, a direct out-of-band rollback is reverted within seconds and the two flap. Git still holds the bad value, so the fix has to go through Git.

**Decision.**
1. The safety gate (`app/domain/safety.py`) runs a fixed chain: human-recency, emergency, **self-heal ownership**, **sync window**, idempotency, blast radius, autonomy level, approval. A repository owned by a self-heal controller is a *blocking* refusal: the platform escalates instead of acting (scenario G).
2. A sync still in flight for the repository is also blocking: acting would race the controller.
3. Blocks outrank asks, so a self-heal conflict is named even when a human also changed the value.
4. The intended remediation path is a revert pull request, human approval and CI, sync confirmed, then verify, run as a saga with a compensation per step (`app/domain/saga.py`). Verify records "cause removed" and "symptom resolved" separately, and a revert that merged but is not yet synced keeps the incident open.

**Not done.** There is no Git PR adapter and no Flux-style 10-minute silent-regression handling. The simulated cluster adapter is the only remediation adapter and labels every result `simulated`.
