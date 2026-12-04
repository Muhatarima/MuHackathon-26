# ADR 5: OpenTelemetry Collector and backend choice

**Status:** proposed; **only the configuration exists, nothing runs.**

**Decision.** Metrics go to Prometheus, logs to Loki, traces to Tempo: all free, local, one backend per signal, and each has a live adapter behind the port (`app/adapters/live.py`). `backend/otel/collector.yaml` is the intended pipeline: OTLP and Prometheus receivers; `memory_limiter`, `resource`, `batch`; `tail_sampling` keeping error and slow traces.

**What is real.** The config file, the three live adapter classes and the degraded-mode model in `app/agent/collect.py` (idempotent ingest keys, labelled DEGRADED banner, replay without double-counting).

**What is not.** No Collector, Prometheus, Loki or Tempo container is in `infra/docker-compose.yml`; no load generator or stand-in services; no fault injection (broken `traceparent`, split tail sampler, dropped exemplars); the live adapters have never been run against a stack. The 90-second outage is simulated by an API call, not a real Collector outage.
