"""AI evidence analysis: the model reads unstructured logs, config diffs and traces.

What the model does (nothing else in the platform does this):
  1. maps each log line to a mesh failure mode,
  2. reads each config diff and judges its intent and whether it fits the failure,
  3. follows a failing trace to the service that originated the failure,
  4. writes a causal narrative that lists what is still unknown.

What rules still decide: severity, the safety chain, lifecycle moves, owner lookup, approvals.
Every ID the model cites is checked against the fixture; unknown IDs are dropped and reported,
never turned into valid ones. The model gives no probabilities: `support` is a three-way label.
"""
import json
from datetime import datetime

from app.agent.changes import FIXTURES
from app.agent.owners import owner_of
from app.agent.suspects import EDGE_PATH
from app.config import settings

FAILURE_MODES = [
    "connection_pool_overflow", "retry_amplification", "rate_limit_shed", "pod_crashloop",
    "canary_regression", "gitops_selfheal_conflict", "other", "unclear",
]
SERVICES = ["gateway-edge", "payments-api", "ledger-service", "kyc-service", "fx-rates-service",
            "fx-rates-cache", "settlement-service", "notification-service"]

SYSTEM = (
    "You are an SRE analyst for a service mesh. You receive logs, trace spans, metrics and recent "
    "config changes for one incident window. Use only the evidence given. Cite IDs exactly as they "
    "appear (LOG-..., SPN-..., MET-..., CFG-...). The edge request path is gateway-edge -> payments-api "
    "-> {ledger-service, kyc-service, fx-rates-service}; fx-rates-cache is NOT on it, so do not match "
    "config by name similarity. A commit message containing 'hotfix' is only a hint about intent, not "
    "proof of an emergency; weigh it against author, timing and the field changed. A caller showing "
    "errors is often the victim: trace to the service whose own limit or state caused them. "
    "Do not give percentages or probabilities. If the evidence does not support a conclusion, use "
    "'unclear' / 'unclear' support and say what is missing in `unknowns`."
)

TOOL = {
    "name": "report_findings",
    "description": "Report the structured analysis of this incident's evidence.",
    "input_schema": {
        "type": "object",
        "required": ["log_findings", "change_assessments", "trace_origin", "narrative", "unknowns"],
        "properties": {
            "log_findings": {"type": "array", "items": {
                "type": "object", "required": ["log_id", "failure_mode", "rationale"],
                "properties": {"log_id": {"type": "string"},
                               "failure_mode": {"type": "string", "enum": FAILURE_MODES},
                               "rationale": {"type": "string"}}}},
            "change_assessments": {"type": "array", "items": {
                "type": "object", "required": ["change_id", "intent", "support", "reasoning"],
                "properties": {"change_id": {"type": "string"},
                               "intent": {"type": "string", "description": "What the author was trying to do"},
                               "support": {"type": "string", "enum": ["supported", "weak", "unclear", "contradicted"],
                                           "description": "Does this change explain the failure?"},
                               "reasoning": {"type": "string"}}}},
            "trace_origin": {"type": "object", "required": ["trace_id", "origin_service", "span_id", "reasoning"],
                             "properties": {"trace_id": {"type": "string"},
                                            "origin_service": {"type": "string", "enum": SERVICES + ["unclear"]},
                                            "span_id": {"type": "string"},
                                            "reasoning": {"type": "string"}}},
            "narrative": {"type": "string", "description": "3-6 sentences, cause to effect, no invented facts"},
            "unknowns": {"type": "array", "items": {"type": "string"}},
        },
    },
}


class AIUnavailable(Exception):
    """The model could not be reached or returned nothing usable."""


def build_input(scenario: str) -> dict:
    """The exact evidence sent to the model. Stored with every run so a failure keeps its input."""
    data = json.loads((FIXTURES / f"scenario-{scenario}.compact.json").read_text(encoding="utf-8"))
    as_of = datetime.fromisoformat(data["window"]["end"])
    changes = []
    for c in data["config_revisions"]:
        age = (as_of - datetime.fromisoformat(c["committed_at"])).total_seconds() / 60
        changes.append({**{k: c[k] for k in ("id", "object_kind", "object_name", "field", "previous_value",
                                             "current_value", "commit_sha", "author", "message",
                                             "is_emergency")},
                        "minutes_before_window_end": round(age),
                        "on_edge_path": c["object_name"] in EDGE_PATH})
    return {
        "scenario": scenario,
        "window": data["window"],
        "logs": data["log_lines"],
        "spans": data["trace_spans"],
        "metrics": [{k: m[k] for k in ("id", "name", "labels", "value")} for m in data["metric_series"]],
        "config_changes": changes,
        "controllers": data.get("controllers", []),
    }


def _call_model(payload: dict) -> dict:
    """The one network call. Tests replace this."""
    if not settings.ANTHROPIC_API_KEY:
        raise AIUnavailable("ANTHROPIC_API_KEY is not set")
    from anthropic import Anthropic
    try:
        client = Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=30.0, max_retries=1)
        resp = client.messages.create(
            model=settings.AI_MODEL, max_tokens=2000, system=SYSTEM,
            tools=[TOOL], tool_choice={"type": "tool", "name": TOOL["name"]},
            messages=[{"role": "user", "content": "Evidence:\n" + json.dumps(payload)}],
        )
    except Exception as exc:  # network, auth, rate limit, timeout
        raise AIUnavailable(f"{type(exc).__name__}: {exc}") from exc
    block = next((b for b in resp.content if getattr(b, "type", "") == "tool_use"), None)
    if block is None:
        raise AIUnavailable("model returned no structured findings")
    return dict(block.input)


def validate(raw: dict, payload: dict) -> dict:
    """Keep only findings that cite real IDs. Report what was dropped."""
    ids = {
        "log": {x["id"] for x in payload["logs"]},
        "change": {x["id"] for x in payload["config_changes"]},
        "span": {x["id"] for x in payload["spans"]},
    }
    trace_ids = {x["trace_id"] for x in payload["spans"]}
    rejected = []

    logs = []
    for f in raw.get("log_findings", []):
        if f.get("log_id") in ids["log"] and f.get("failure_mode") in FAILURE_MODES:
            logs.append(f)
        else:
            rejected.append(f"log_finding {f.get('log_id')}")
    changes = []
    for a in raw.get("change_assessments", []):
        if a.get("change_id") in ids["change"] and a.get("support") in ("supported", "weak", "unclear", "contradicted"):
            changes.append(a)
        else:
            rejected.append(f"change_assessment {a.get('change_id')}")

    origin = raw.get("trace_origin") or {}
    svc = origin.get("origin_service")
    if svc in SERVICES and origin.get("span_id") in ids["span"] and origin.get("trace_id") in trace_ids:
        origin = {**origin, "owner": owner_of(svc)}  # owner is a lookup, not a model claim
    else:
        if origin:
            rejected.append(f"trace_origin {origin.get('span_id')}")
        origin = None

    unknowns = [str(u) for u in raw.get("unknowns", [])]
    if rejected:
        unknowns.append(f"{len(rejected)} model citation(s) did not match the evidence and were dropped")
    narrative = str(raw.get("narrative", "")).strip()
    needs_review = not narrative or (not changes and origin is None)
    return {"log_findings": logs, "change_assessments": changes, "trace_origin": origin,
            "narrative": narrative, "unknowns": unknowns, "rejected_refs": rejected,
            "needs_manual_review": needs_review}


def run(scenario: str) -> tuple[dict, dict]:
    """Return (input, validated findings). Raises AIUnavailable; the caller keeps the input."""
    payload = build_input(scenario)
    return payload, validate(_call_model(payload), payload)
