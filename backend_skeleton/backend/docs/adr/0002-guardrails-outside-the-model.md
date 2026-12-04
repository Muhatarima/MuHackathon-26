# ADR 2: Guardrails are code outside the model

**Status:** accepted. **Context:** logs, commit messages and span attributes are attacker-influenced text, and a model can be wrong, malformed or looping. A prompt is not a control.

**Decision.** `app/domain/guardrails.py` and `app/domain/agent.py` enforce, in plain code, before anything the model says has an effect:

- **Input:** untrusted text is scanned for injected instructions. Hits are flagged as evidence (`prompt_injection_flagged`), shown to the operator, and the text shown to a model is wrapped as data with the instruction redacted. Nothing in it is ever followed.
- **Tool:** only allowlisted tools; arguments validated against a schema; write tools need an idempotency key and a dry-run flag; no shell and no raw cluster write exist as tools.
- **Output:** model output must parse and match the step schema; every cited evidence ID must exist in the store; unknown IDs are rejected; there is no probability field.
- **Policy:** autonomy level (L0-L3) and an action allowlist. Git remediation and anything non-idempotent need a named human at L2. The level is set only through `/agent/autonomy` by a human; no model output can raise it, and a request may only lower it.
- **Budget:** per run max steps, tool calls, tokens and wall-clock; max executed actions per hour; identical-call loop detection. A breach stops the run, escalates the incident and keeps the trajectory.

The agent never writes incident state. It returns proposals; the application layer applies a human decision through the same lifecycle and permission checks as a person.

**Evidence.** `tests/test_agent_controls.py`, `tests/test_scenarios_ir.py::test_Q_*` and `::test_R_*`. Scenario R scripts a faulty model (`fixtures/agentic/llm-faults.json`); each fault is rejected by its named guardrail and the loop budget stops it.
