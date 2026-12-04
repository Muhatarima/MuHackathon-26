# ADR 4: Transactional outbox and an append-only event stream

**Status:** accepted, partly implemented.

**Outbox.** `/actions` writes the action dispatch and the notification to the `outbox` table in the same transaction as the state change, keyed by the idempotency key (unique). A separate process (`python -m app.worker`) drains it. A crash between state change and dispatch loses nothing; a redelivery cannot duplicate because the key is unique and the simulated cluster is idempotent by key. Tests: `tests/test_patterns.py::test_outbox_*`, `tests/test_agent_api.py::test_two_processes_*`.

**Event stream.** Agent trajectories are stored as append-only events (`agent_events`). `replay_trajectory` rebuilds the run summary from the events alone and a test checks it matches the live result; the dashboard replays a run step by step from the same events. **Not done:** incident state is still a mutable row; the history table is an audit log, not the source of truth, and there are no separate read-model projections.
