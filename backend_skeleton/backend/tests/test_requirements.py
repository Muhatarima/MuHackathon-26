"""Statement checks: history events, one test per status code, lifecycle, fixture traps."""
import json, os, tempfile
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t3.db")
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.store import reset_db, db
from app.agent import ai_reasoner

H = lambda u: {"X-User": u}
SRE, PLAT, OWN, MGR, AGENT = H("sre-demo"), H("platform-demo"), H("owner-demo"), H("manager-demo"), H("auto-agent")


@pytest.fixture()
def c(monkeypatch):
    def down(_): raise ai_reasoner.AIUnavailable("no key in tests")
    monkeypatch.setattr(ai_reasoner, "_call_model", down)
    with TestClient(app) as client:
        reset_db()
        yield client


def to_plan(c, s):
    i = f"INC-{s}"
    a = c.post(f"/incidents/{i}/analysis", headers=AGENT).json()
    c.post(f"/incidents/{i}/attribution/accept", headers=SRE)
    p = c.post(f"/incidents/{i}/plans", json={}, headers=AGENT).json()
    return i, a, p


def body(p, key="k"):
    a = p["actions"][0]
    return {"plan_id": p["plan_id"], "action_id": a["action_id"], "action": a["action"],
            "target": a["target"], "idempotency_key": key}


def finish(c, i, p, key="k", observed=0.0005):
    if p["incident_status"] == "AWAITING_APPROVAL":
        assert c.post(f"/incidents/{i}/approvals", headers=PLAT, json={"plan_id": p["plan_id"], "decision": "approve"}).status_code == 200
    assert c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p, key)).status_code == 200
    assert c.post(f"/incidents/{i}/verification", headers=AGENT, json={"observed_error_rate": observed}).status_code == 200


def events(c, i):
    return c.get(f"/incidents/{i}", headers=SRE).json()["history"]


# ---------------------------------------------------------------- 3. history events
REQUIRED = ["incident_detected", "indicator_computed", "cause_attributed", "cause_declined", "severity_changed",
            "plan_proposed", "approval_requested", "action_executed", "action_replayed", "action_refused",
            "recovery_verified", "incident_resolved", "incident_escalated"]


def test_all_required_history_events_are_written_with_fields(c):
    seen = {}
    i, _, p = to_plan(c, "A")
    assert c.patch(f"/incidents/{i}", json={"severity": "SEV-2", "reason": "demo"}, headers=SRE).status_code == 200
    c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))                  # refused: no approval
    finish(c, i, p)
    c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))                  # replay
    assert c.post(f"/incidents/{i}/closure", headers=SRE, json={}).status_code == 200
    for h in events(c, i): seen[h["event_type"]] = h
    j, _, _ = to_plan(c, "G")                                                       # escalated by self-heal
    for h in events(c, j): seen[h["event_type"]] = h
    c.post("/incidents/INC-B/analysis", headers=AGENT)
    c.post("/incidents/INC-B/attribution", headers=SRE, json={
        "object_kind": "x", "object_name": "x", "field": "x", "previous_value": "", "current_value": "",
        "change_event": "x", "actor": "sre-demo", "decline": True, "reason": "unsure"})
    for h in events(c, "INC-B"): seen[h["event_type"]] = h
    missing = [e for e in REQUIRED if e not in seen]
    assert not missing, missing
    for e in REQUIRED:
        h = seen[e]
        assert h["timestamp"] and h["actor"] and h["role"] and h["entity_id"] and h["note"], (e, h)


# ---------------------------------------------------------------- 4. status codes
def test_422_invalid_input_uses_error_body(c):
    r = c.post("/incidents/INC-A/actions", headers=AGENT, json={"plan_id": "x"})
    assert r.status_code == 422 and set(r.json()) == {"error", "message", "detail"}


def test_404_unknown_records_never_substituted(c):
    assert c.get("/incidents/INC-ZZ", headers=SRE).status_code == 404
    i, _, p = to_plan(c, "A")
    bad = body(p); bad["plan_id"] = "PLAN-999"
    r = c.post(f"/incidents/{i}/actions", headers=AGENT, json=bad)
    assert r.status_code == 404 and r.json()["error"] == "NOT_FOUND"


def test_403_missing_permission(c):
    r = c.post("/incidents/INC-A/analysis", headers=MGR)
    assert r.status_code == 403 and r.json()["error"] == "FORBIDDEN"


def test_409_recent_human_change(c):
    i, _, p = to_plan(c, "A")
    r = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))
    assert r.status_code == 409 and r.json()["error"] == "RECENT_HUMAN_CHANGE"


def test_409_missing_approval(c):
    i, _, p = to_plan(c, "A")
    with db() as con:   # an emergency-pattern commit that nobody has approved
        plan = json.loads(con.execute("SELECT actions FROM plans WHERE id=?", (p["plan_id"],)).fetchone()[0])
        plan[0]["guard"] = "emergency_pattern"
        con.execute("UPDATE plans SET actions=? WHERE id=?", (json.dumps(plan), p["plan_id"]))
    r = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))
    assert r.status_code == 409 and r.json()["error"] == "APPROVAL_REQUIRED"


def test_409_wrong_status(c):
    r = c.post("/incidents/INC-A/plans", json={}, headers=AGENT)
    assert r.status_code == 409 and r.json()["error"] == "INVALID_TRANSITION"


def test_409_closure_without_verification_is_refused_and_recorded(c):
    r = c.post("/incidents/INC-A/closure", headers=SRE, json={})
    assert r.status_code == 409 and r.json()["error"] == "VERIFICATION_REQUIRED"
    assert "action_refused" in [h["event_type"] for h in events(c, "INC-A")]


def test_200_replay_returns_original_outcome(c):
    i, _, p = to_plan(c, "E")
    first = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p)).json()
    again = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["before"] == first["before"] and again.json()["after"] == first["after"]


def test_503_when_ai_unavailable(c):
    r = c.post("/incidents/INC-A/ai-analysis", headers=AGENT)
    assert r.status_code == 503 and r.json()["error"] == "AI_UNAVAILABLE"


def test_check_order_replay_beats_state_check(c):
    i, _, p = to_plan(c, "E")
    c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))     # incident now VERIFYING, not EXECUTING
    assert c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p)).status_code == 200
    new_key = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p, "other"))
    assert new_key.status_code == 409                                  # a different key hits the state check


# ---------------------------------------------------------------- 5. lifecycle
def test_double_verify_replays_instead_of_logging_twice(c):
    i, _, p = to_plan(c, "E")
    c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))
    first = c.post(f"/incidents/{i}/verification", headers=AGENT, json={}).json()
    second = c.post(f"/incidents/{i}/verification", headers=AGENT, json={})
    assert second.status_code == 200 and second.json()["replayed"] is True
    assert second.json()["error_rate"] == first["error_rate"]
    kinds = [h["event_type"] for h in events(c, i)]
    assert kinds.count("recovery_verified") == 1 and "action_replayed" in kinds


def test_reopen_keeps_original_closure(c):
    i, _, p = to_plan(c, "E")
    finish(c, i, p)
    assert c.post(f"/incidents/{i}/closure", headers=SRE, json={"recovery": "first"}).status_code == 200
    assert c.post(f"/incidents/{i}/reopen", json={}, headers=SRE).status_code == 422          # reason required
    assert c.post(f"/incidents/{i}/reopen", json={"reason": "errors came back"}, headers=PLAT).status_code == 403
    r = c.post(f"/incidents/{i}/reopen", json={"reason": "errors came back"}, headers=SRE)
    assert r.status_code == 200 and r.json()["status"] == "ATTRIBUTING"
    inc = c.get(f"/incidents/{i}", headers=SRE).json()
    assert inc["status"] == "ATTRIBUTING" and inc["verified"] == 0
    assert inc["closure_history"][0]["recovery"] == "first"
    assert c.post(f"/incidents/{i}/closure", headers=SRE, json={}).status_code == 409         # needs fresh verification
    assert c.post("/incidents/INC-A/reopen", json={"reason": "x"}, headers=SRE).status_code == 409   # only RESOLVED


# ---------------------------------------------------------------- 8. fixture traps
def test_fx_rates_cache_is_never_blamed_by_name(c):
    for s in "ABCDEFGH":
        for sug in c.get(f"/incidents/INC-{s}/suspects", headers=SRE).json():
            if sug["object"] == "fx-rates-cache":
                assert sug["score"] < 50, (s, sug)
    a = c.post("/incidents/INC-A/analysis", headers=AGENT).json()
    assert a["proposed_cause"]["object_name"] not in ("fx-rates-cache",)


def test_B_below_page_threshold_sev2_no_page(c):
    a = c.post("/incidents/INC-B/analysis", headers=AGENT).json()
    assert a["severity"] == "SEV-2" and not a["ladder"]["page"]
    assert 0.5 < a["ladder"]["burn_rate"] < 1.0   # corrected reading: 18 of 25,758 = 0.7x


def test_C_mesh_rejects_are_not_failures(c):
    a = c.post("/incidents/INC-C/analysis", headers=AGENT).json()
    assert a["severity"] == "SEV-3" and not a["ladder"]["page"]


def test_D_shows_amplification_factor(c):
    a = c.post("/incidents/INC-D/analysis", headers=AGENT).json()
    assert a["amplification"]["factor"] > 1.5


def test_E_pod_crash_restart_no_config_change(c):
    i, a, p = to_plan(c, "E")
    assert a["proposed_cause"]["object_kind"] == "Pod" and p["actions"][0]["action"] == "restart_pod"
    assert p["incident_status"] == "EXECUTING"


def test_F_human_change_proposes_and_waits(c):
    i, a, p = to_plan(c, "F")
    assert p["incident_status"] == "AWAITING_APPROVAL" and p["actions"][0]["guard"] in ("human_recency", "emergency_pattern")


def test_G_selfheal_escalates(c):
    i, a, p = to_plan(c, "G")
    assert p["incident_status"] == "ESCALATED" and p["actions"][0]["guard"] == "selfheal_conflict"
    r = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p))
    assert r.status_code == 409 and r.json()["error"] == "SELFHEAL_CONFLICT"


def test_H_fix_fails_twice_then_escalates(c):
    i, a, p = to_plan(c, "H")
    if p["incident_status"] == "AWAITING_APPROVAL":
        c.post(f"/incidents/{i}/approvals", headers=PLAT, json={"plan_id": p["plan_id"], "decision": "approve"})
    c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p, "h1"))
    assert c.post(f"/incidents/{i}/verification", headers=AGENT, json={}).json()["recovered"] is False
    p2 = c.post(f"/incidents/{i}/plans", json={}, headers=AGENT).json()
    if p2["incident_status"] == "AWAITING_APPROVAL":
        c.post(f"/incidents/{i}/approvals", headers=PLAT, json={"plan_id": p2["plan_id"], "decision": "approve"})
    c.post(f"/incidents/{i}/actions", headers=AGENT, json=body(p2, "h2"))
    r = c.post(f"/incidents/{i}/verification", headers=AGENT, json={}).json()
    assert r["status"] == "ESCALATED"


# ---------------------------------------------------------------- 6. role screens
def test_owner_reject_records_correction_and_sends_to_review(c):
    c.post("/incidents/INC-A/analysis", headers=AGENT)
    r = c.post("/incidents/INC-A/ai-corrections", headers=OWN, json={
        "target": "attribution", "original": "DestinationRule/ledger-service maxConnections",
        "corrected": "rejected by service owner", "reason": "freeze was approved"})
    assert r.status_code == 200
    r = c.post("/incidents/INC-A/attribution", headers=OWN, json={
        "object_kind": "n/a", "object_name": "n/a", "field": "n/a", "previous_value": "", "current_value": "",
        "change_event": "n/a", "actor": "owner-demo", "decline": True, "reason": "Rejected by service owner"})
    assert r.status_code == 200 and r.json()["status"] == "NEEDS_REVIEW"
    kinds = [h["event_type"] for h in events(c, "INC-A")]
    assert "ai_correction_recorded" in kinds and "cause_declined" in kinds


def test_manager_sees_budget_but_cannot_act(c):
    b = c.get("/budget", headers=MGR).json()
    assert b["incidents"] == sorted(b["incidents"], key=lambda x: -x["error_budget_consumed"])
    assert c.post("/incidents/INC-A/attribution/accept", headers=MGR).status_code == 403
