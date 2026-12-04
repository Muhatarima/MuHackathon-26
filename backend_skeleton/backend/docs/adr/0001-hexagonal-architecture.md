# ADR 1: Hexagonal architecture

**Status:** accepted. **Context:** judges may swap fixtures, telemetry backends or the model, and the platform must keep working.

**Decision.** `app/domain` is pure Python: SLO arithmetic, attribution, safety gate, guardrails, lifecycle, the bounded agent loop. It talks to the world only through `typing.Protocol` ports (`app/domain/ports.py`): `MetricsQuery`, `LogQuery`, `TraceQuery`, `ChangeEvent`, `Remediation`, `Reasoning`, `Notification`, `AuditStore`, `Clock`. `app/adapters` implements them (fixtures, live Prometheus/Loki/Tempo, simulated cluster, rules/LLM/fault reasoning). `config/adapters.yaml` (or `ADAPTER_<PORT>` env vars) picks one adapter per port.

**Enforcement.** `tests/test_architecture.py` parses every file under `app/domain` with `ast` and fails on an import of an adapter, framework, DB driver, HTTP client, LLM SDK, telemetry client, Git or Kubernetes library. `tests/test_agent_controls.py::test_swap_adapter_by_configuration_only` runs one incident on two reasoning adapters by changing configuration only.

**Consequences.** The FastAPI layer (`app/core`) is the driving adapter and still contains some logic from Part I (`logic.py`, `routes.py`); it delegates the lifecycle table, SLO arithmetic and the safety gate to the domain, but the move is incremental, not complete.
