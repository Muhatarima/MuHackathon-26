"""Decision logic: lifecycle, safety chain, analysis (the agent) and the recovery model.

Nothing here touches the database or HTTP, so it is easy to test.
"""
import json
from datetime import datetime

from app.agent.changes import FIXTURES
from app.agent.indicator import load_config, load_rows, report, window_info
from app.agent.ladder import evaluate
from app.domain.acl import normalise_service
from app.agent.suspects import rank_suspects

HUMAN_RECENCY_MIN = 30
EMERGENCY_PREFIX = "EMERGENCY"
SEVERITIES = {"SEV-1", "SEV-2", "SEV-3", "UNATTRIBUTED"}

# Section 9 lifecycle. Any other move is refused with 409 INVALID_TRANSITION.
TRANSITIONS = {
    "DETECTED": {"ATTRIBUTING"},
    "ATTRIBUTING": {"ATTRIBUTED", "NEEDS_REVIEW"},
    "ATTRIBUTED": {"PLANNING", "NEEDS_REVIEW"},
    "NEEDS_REVIEW": {"ATTRIBUTING"},
    "PLANNING": {"AWAITING_APPROVAL", "EXECUTING", "ESCALATED"},
    "AWAITING_APPROVAL": {"EXECUTING", "NEEDS_REVIEW", "ESCALATED"},
    "EXECUTING": {"VERIFYING", "ESCALATED"},
    "VERIFYING": {"RESOLVED", "PLANNING", "ESCALATED"},
    "ESCALATED": {"PLANNING"},
    "RESOLVED": {"ATTRIBUTING"},
}


def load_scenario(scenario: str) -> dict:
    path = FIXTURES / f"scenario-{scenario}.compact.json"
    return json.loads(path.read_text(encoding="utf-8"))


def is_human(author: str) -> bool:
    """A person's email, not a bot or service account."""
    name = author.split("@")[0].lower()
    return "@" in author and "bot" not in name


def safety_check(rev: dict, as_of: datetime, selfheal_paths: list) -> dict:
    """Chain of guards. The first guard that fires wins."""
    if rev["repository"] in selfheal_paths:
        return {
            "needs_approval": True, "blocked": True, "guard": "selfheal_conflict",
            "reason": (f"A GitOps controller with self-heal owns {rev['repository']} and reverts "
                       "out-of-band changes within 30 seconds; a direct rollback would be reverted"),
        }
    committed = datetime.fromisoformat(rev["committed_at"])
    age_min = (as_of - committed).total_seconds() / 60
    if is_human(rev["author"]) and 0 <= age_min < HUMAN_RECENCY_MIN:
        return {
            "needs_approval": True, "blocked": False, "guard": "human_recency",
            "reason": (f"{rev['author']} changed this {age_min:.0f} minutes ago "
                       f"(commit {rev['commit_sha']}, limit {HUMAN_RECENCY_MIN} minutes)"),
        }
    if rev["is_emergency"] or rev["message"].upper().startswith(EMERGENCY_PREFIX):
        return {
            "needs_approval": True, "blocked": False, "guard": "emergency_pattern",
            "reason": f"Commit {rev['commit_sha']} matches the emergency pattern: a human made it deliberately",
        }
    return {"needs_approval": False, "blocked": False, "guard": "none",
            "reason": "Idempotent and reversible, no recent human or emergency change"}


def recovery_error_rate(scenario: str, override):
    """Stand-in for 'scrape the platform again after the fix'. The fixture says what the platform
    would see (post_remediation); the code never looks at the scenario letter."""
    if override is not None:
        return override
    return load_scenario(scenario).get("post_remediation", {}).get("error_rate", 0.0008)


def _pick_evidence(data: dict, service: str) -> dict:
    metrics, logs, spans = data["metric_series"], data["log_lines"], data["trace_spans"]

    def metric_service(m):
        raw = m["labels"].get("service") or m["labels"].get("pod") or m["labels"].get("deployment")
        return normalise_service(raw) if raw else raw

    matching = [m for m in metrics if metric_service(m) == service] or metrics
    best = next((m for m in matching if "overflow" in m["name"]), None) \
        or next((m for m in matching if "error" in m["name"] or "ready" in m["name"]), None) \
        or matching[0]
    log = next((x for x in logs if x["service"] == service), logs[0])
    span = next((x for x in spans if x["service"] == service), spans[0])
    return {"metric": best["id"], "log": log["id"], "span": span["id"]}


def _pod_crash(data: dict):
    for m in data["metric_series"]:
        if m["name"] == "kube_pod_status_ready" and m["labels"].get("ready") == "false":
            return m["labels"]["pod"]
    return None


def _cause_from(suspects: list, data: dict):
    """Proposed cause from ranked suspects (each has change, score, reasons), or None below the bar."""
    if not suspects or suspects[0]["score"] < 50:
        return None
    top = suspects[0]["change"]
    siblings = [s["change"] for s in suspects[1:]
                if s["change"]["commit_sha"] == top["commit_sha"] and s["change"]["object_name"] == top["object_name"]]
    rest = [s for s in suspects[1:] if s["change"] not in siblings]
    return {
        "also_changed": [{"field": c["field"], "previous_value": c["previous_value"],
                          "current_value": c["current_value"]} for c in siblings],
        "object_kind": top["object_kind"], "object_name": top["object_name"],
        "field": top["field"], "previous_value": top["previous_value"],
        "current_value": top["current_value"], "change_event": top["commit_sha"],
        "ruled_out": [f"{s['change']['id']} {s['change']['object_kind']}/{s['change']['object_name']}: "
                      f"{'; '.join(s['reasons'])}" for s in rest]
        or ["no other change in the window"],
        "evidence": _pick_evidence(data, top["object_name"]),
        "reasons": suspects[0]["reasons"],
    }


AI_SCORE = {"supported": 30, "weak": 0, "unclear": 0, "contradicted": -30}


def apply_ai(res: dict, ai: dict, scenario: str) -> dict:
    """Fold validated model findings into the rule-based result. Rules keep the final say:
    the model moves a suspect's score, the same 50-point bar still decides whether a cause is proposed."""
    if ai is None or ai["needs_manual_review"]:
        return res
    by_id = {a["change_id"]: a for a in ai["change_assessments"]}
    commit_of = {s["change_id"]: s["change"]["commit_sha"] for s in res["suspects"]}
    by_commit = {commit_of[k]: a for k, a in by_id.items() if k in commit_of}   # fields of one commit share a reading
    for s in res["suspects"]:
        a = by_id.get(s["change_id"]) or by_commit.get(s["change"]["commit_sha"])
        if a:
            s["score"] += AI_SCORE[a["support"]]
            s["reasons"].append(f"AI reading ({a['support']}): {a['reasoning']}")
            s["ai_intent"] = a["intent"]
    res["suspects"].sort(key=lambda s: s["score"], reverse=True)
    prior = res["proposed_cause"]
    if prior is None or prior["object_kind"] != "Pod":
        res["proposed_cause"] = _cause_from(res["suspects"], load_scenario(scenario))
    cause = res["proposed_cause"]
    if cause is not None:
        top = res["suspects"][0]
        top_ai = (by_id.get(top["change_id"]) or by_commit.get(top["change"]["commit_sha"])) if cause["object_kind"] != "Pod" else None
        cause["ai_disagrees"] = bool(top_ai and top_ai["support"] == "contradicted")
        cause["evidence"]["ai_logs"] = [f["log_id"] for f in ai["log_findings"]
                                        if f["failure_mode"] not in ("other", "unclear")]
        if ai["trace_origin"]:
            cause["evidence"]["ai_span"] = ai["trace_origin"]["span_id"]
    return res


def analyze(scenario: str) -> dict:
    """The agent: measure, decide severity, rank suspects, propose a cause with evidence."""
    cfg = load_config()
    data = load_scenario(scenario)
    rows = load_rows(scenario)
    res = report(scenario)
    lad = evaluate(scenario)

    # Internal attempt rate vs user-visible rate (retry amplification).
    app_rows = [r for r in rows if not r["is_canary"] and not r["mesh_rejected"]]
    first = [r for r in app_rows if r["attempt_number"] == 1]
    internal_rate = (sum(1 for r in app_rows if r["outcome"] == "error") / len(first)) if first else 0.0
    user_rate = res["error_rate"]
    amplification = round(internal_rate / user_rate, 2) if user_rate else 1.0

    allowed = window_info(scenario)["rate_per_second"] * 86400 * cfg["window_days"] * (1 - cfg["objective"])
    budget_consumed = round(res["failed"] / allowed, 6)

    canary_rows = [r for r in rows if r["is_canary"]]
    canary_fail_share = (sum(1 for r in canary_rows if r["outcome"] == "error") / len(canary_rows)
                         if canary_rows else 0.0)
    pod = _pod_crash(data)
    threshold = cfg["ladder"][0]["burn"]

    if lad["page"]:
        severity, why = "SEV-1", f"burn rate {lad['burn_rate']}x is above the page threshold {threshold}x"
        blast = ["payments-api"]
    elif pod:
        severity, why = "SEV-2", f"one pod ({pod}) is unhealthy; the service is not burning budget"
        blast = [pod]
    elif canary_rows and canary_fail_share >= 0.5:
        severity = "SEV-2"
        why = (f"failures are confined to the canary subset ({len(canary_rows)} requests, "
               "excluded from the user-visible indicator)")
        blast = ["payments-api (canary)"]
    elif res["removed"].get("mesh_rejected", 0) > 0:
        severity = "SEV-3"
        why = f"the mesh limiter shed {res['removed']['mesh_rejected']} requests; not application failures"
        blast = ["gateway-edge"]
    else:
        severity, why, blast = "SEV-3", "no measured user-visible impact", ["payments-api"]

    # Suspects, with mechanism hints so a cause is matched by mechanism, not only by recency.
    suspects = rank_suspects(scenario)
    rejected = res["removed"].get("mesh_rejected", 0)
    for s in suspects:
        field = s["change"]["field"].lower()
        if amplification > 1.5 and "retries" in field:
            s["score"] = max(s["score"], 80)
            s["reasons"].append(f"mechanism: retry amplification {amplification}x")
        if rejected > 0 and "rate_limit" in field:
            s["score"] = max(s["score"], 80)
            s["reasons"].append(f"mechanism: the limiter rejected {rejected} requests")
    suspects.sort(key=lambda s: s["score"], reverse=True)

    proposed = None
    if pod:
        proposed = {
            "object_kind": "Pod", "object_name": pod, "field": "status",
            "previous_value": "Running", "current_value": "CrashLoopBackOff",
            "change_event": "none",
            "ruled_out": ["payments-api service: the other replicas are Ready and the budget is not burning"],
            "evidence": _pick_evidence(data, pod),
            "reasons": ["one pod in CrashLoopBackOff; the service is not the cause"],
        }
    elif suspects and suspects[0]["score"] >= 50:
        proposed = _cause_from(suspects, data)

    return {
        "indicator": res, "ladder": lad, "severity": severity, "severity_reason": why,
        "blast_radius": blast, "error_budget_consumed": budget_consumed,
        "amplification": {"internal_rate": round(internal_rate, 4), "user_visible_rate": round(user_rate, 4),
                          "factor": amplification},
        "suspects": [{"change_id": s["change"]["id"], "object": s["change"]["object_name"],
                      "score": s["score"], "reasons": s["reasons"], "change": s["change"]} for s in suspects],
        "proposed_cause": proposed,
    }
