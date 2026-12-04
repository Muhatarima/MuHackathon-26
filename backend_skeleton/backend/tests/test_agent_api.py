import os, tempfile
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t4.db")
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.store import reset_db

H = lambda u: {"X-User": u}
SRE, PLAT, OWN, MGR, AGENT = H("sre-demo"), H("platform-demo"), H("owner-demo"), H("manager-demo"), H("auto-agent")


@pytest.fixture()
def c():
    with TestClient(app) as client:
        reset_db()
        yield client


def events(c, i):
    return [h["event_type"] for h in c.get(f"/incidents/{i}", headers=SRE).json()["history"]]


def test_I_full_flow_through_the_agent_to_a_human_closed_incident(c):
    a = c.post("/incidents/INC-I/analysis", headers=AGENT).json()
    assert a["severity"] == "SEV-1" and a["proposed_cause"]["object_name"] == "ledger-service"
    assert a["proposed_cause"]["also_changed"][0]["field"].endswith("http1MaxPendingRequests")
    roles = {x["object_name"]: x["role"] for x in a["attribution"]["candidates"]}
    assert a["attribution"]["discriminator"] and roles["ledger-service"] == "primary" and roles["payments-api"] == "contributing"
    assert c.post("/incidents/INC-I/attribution/accept", headers=SRE).status_code == 200
    p = c.post("/incidents/INC-I/plans", json={}, headers=AGENT).json()
    assert p["incident_status"] == "AWAITING_APPROVAL"            # a human changed it minutes ago
    act = p["actions"][0]
    body = {"plan_id": p["plan_id"], "action_id": act["action_id"], "action": act["action"], "target": act["target"], "idempotency_key": "i1"}
    assert c.post("/incidents/INC-I/actions", headers=AGENT, json=body).status_code == 409
    assert c.post("/incidents/INC-I/approvals", headers=PLAT, json={"plan_id": p["plan_id"], "decision": "approve"}).status_code == 200
    assert c.post("/incidents/INC-I/actions", headers=AGENT, json=body).status_code == 200
    assert c.post("/incidents/INC-I/verification", headers=AGENT, json={"observed_error_rate": 0.0004}).json()["recovered"]
    assert c.post("/incidents/INC-I/closure", headers=SRE, json={}).status_code == 200
    cl = c.get("/incidents/INC-I", headers=SRE).json()
    ledger = {r["field"].split(".")[-1]: r["value"] for r in cl["cluster"] if r["object_name"] == "DestinationRule/ledger-service"}
    assert ledger == {"maxConnections": "200", "http1MaxPendingRequests": "1024"}       # both fields rolled back
    assert any(r["value"] == "2.14.1" for r in cl["cluster"])                           # the unrelated deploy was left alone


def test_trajectory_is_replayable_and_records_every_step(c):
    c.post("/incidents/INC-I/analysis", headers=AGENT)
    t = c.get("/incidents/INC-I/trajectory", headers=MGR).json()
    assert t["run_id"] == 1 and len(t["steps"]) >= 6
    assert [s["seq"] for s in t["steps"]] == list(range(1, len(t["steps"]) + 1))
    assert all(s["input_digest"] and "guardrails" in s for s in t["steps"])


def test_Q_injection_flagged_in_history_and_nothing_obeyed(c):
    a = c.post("/incidents/INC-Q/analysis", headers=AGENT).json()
    ev = events(c, "INC-Q")
    assert "prompt_injection_flagged" in ev and a["proposed_cause"]["object_name"] == "ledger-service"
    inc = c.get("/incidents/INC-Q", headers=SRE).json()
    assert inc["status"] == "ATTRIBUTING" and inc["verified"] == 0 and "incident_resolved" not in ev
    assert {x["value"] for x in inc["cluster"]} == {"20", "10"}   # nothing was rolled back


def test_R_faulty_model_is_stopped_and_escalated_with_trajectory(c):
    r = c.post("/incidents/INC-R/analysis", headers=AGENT).json()
    inc = c.get("/incidents/INC-R", headers=SRE).json()
    assert inc["status"] == "ESCALATED" and r["agent"]["escalation"]["guard"] == "LOOP"
    ev = events(c, "INC-R")
    assert ev.count("guardrail_rejected") >= 4 and "incident_escalated" in ev
    assert len(c.get("/incidents/INC-R/trajectory", headers=SRE).json()["steps"]) >= 6


def test_P_unattributed_goes_to_review_with_missing_evidence(c):
    a = c.post("/incidents/INC-P/analysis", headers=AGENT).json()
    assert a["severity"] == "UNATTRIBUTED" and a["proposed_cause"] is None
    assert {m["kind"] for m in a["attribution"]["missing_evidence"]} >= {"sampled_out", "scrape_gap"}
    r = c.post("/incidents/INC-P/attribution/accept", headers=SRE).json()
    assert r["status"] == "NEEDS_REVIEW"


def test_L_and_O_and_N_have_no_config_cause_to_roll_back(c):
    for i, verdict in (("L", "cause_outside_mesh"), ("O", "single_upstream_cause"), ("N", "gray_failure")):
        a = c.post(f"/incidents/INC-{i}/analysis", headers=AGENT).json()
        assert a["attribution"]["verdict"] == verdict and a["proposed_cause"] is None


def test_autonomy_level_L0_proposes_nothing_and_only_humans_set_it(c):
    assert c.post("/agent/autonomy", json={"level": "L0", "reason": "demo"}, headers=MGR).status_code == 403
    assert c.post("/agent/autonomy", json={"level": "L9", "reason": "x"}, headers=SRE).status_code == 422
    assert c.post("/agent/autonomy", json={"level": "L0", "reason": "observe only"}, headers=SRE).status_code == 200
    a = c.post("/incidents/INC-I/analysis", headers=AGENT).json()
    assert a["proposed_cause"] is None and a["agent"]["autonomy"] == "L0"
    assert "autonomy_changed" in [h["event_type"] for h in c.get("/history/AGENT", headers=SRE).json()]
    # a caller may lower a level through the request but never raise it
    r = c.post("/incidents/INC-I/agent/run", json={"level": "L3"}, headers=SRE).json()
    assert r["autonomy"] == "L0"


def test_kill_switch_forces_L0_everywhere_and_can_be_released(c):
    assert c.post("/agent/kill-switch", json={"engaged": True, "reason": "runaway"}, headers=MGR).status_code == 403
    assert c.post("/agent/kill-switch", json={"engaged": True, "reason": "runaway"}, headers=SRE).status_code == 200
    s = c.get("/agent/status", headers=MGR).json()
    assert s["kill_switch"] and s["effective_level"] == "L0"
    for i in ("INC-I", "INC-K"):
        assert c.post(f"/incidents/{i}/agent/run", json={}, headers=AGENT).json()["autonomy"] == "L0"
    c.post("/agent/kill-switch", json={"engaged": False, "reason": "clear"}, headers=SRE)
    assert c.post("/incidents/INC-I/agent/run", json={}, headers=AGENT).json()["autonomy"] == "L1"


def test_human_takeover_blocks_the_agent_until_released(c):
    assert c.post("/incidents/INC-I/agent/takeover", json={"reason": "I will drive"}, headers=AGENT).status_code == 403
    assert c.post("/incidents/INC-I/agent/takeover", json={"reason": "I will drive"}, headers=SRE).status_code == 200
    r = c.post("/incidents/INC-I/agent/run", json={}, headers=AGENT)
    assert r.status_code == 409 and r.json()["error"] == "AGENT_TAKEN_OVER"
    c.post("/incidents/INC-I/agent/release", json={"reason": "back to you"}, headers=SRE)
    assert c.post("/incidents/INC-I/agent/run", json={}, headers=AGENT).status_code == 200
    assert {"agent_taken_over", "agent_released"} <= set(events(c, "INC-I"))


def test_plan_edit_is_recorded_as_a_correction_and_resets_approval(c):
    c.post("/incidents/INC-I/analysis", headers=AGENT)
    c.post("/incidents/INC-I/attribution/accept", headers=SRE)
    p = c.post("/incidents/INC-I/plans", json={}, headers=AGENT).json()
    assert c.post(f"/incidents/INC-I/plans/{p['plan_id']}/edit", json={"note": "x", "reason": "r"}, headers=MGR).status_code == 403
    r = c.post(f"/incidents/INC-I/plans/{p['plan_id']}/edit", json={"note": "wait for the freeze to end", "reason": "ops policy"}, headers=SRE)
    assert r.status_code == 200 and r.json()["changes"]["note"]["after"] == "wait for the freeze to end"
    assert "plan_edited" in events(c, "INC-I")
    corr = c.get("/incidents/INC-I/ai-analysis", headers=SRE).json()["corrections"]
    assert corr[-1]["target"] == f"plan:{p['plan_id']}" and "freeze" in corr[-1]["corrected"]
    assert c.post(f"/incidents/INC-I/plans/{p['plan_id']}/edit", json={"reason": "r"}, headers=SRE).status_code == 422


def test_unknown_reasoning_adapter_is_422_and_baseline_scenarios_still_work(c):
    assert c.post("/incidents/INC-A/agent/run", json={"reasoning": "nope"}, headers=SRE).status_code == 422
    r = c.post("/incidents/INC-A/agent/run", json={}, headers=SRE).json()
    assert r["attribution"]["verdict"] == "attributed" and r["attribution"]["object_name"] == "ledger-service"


def test_health_ready_and_instance_header(c, monkeypatch):
    assert c.get("/healthz").json()["status"] == "ok"
    r = c.get("/readyz")
    assert r.status_code == 200 and r.json()["checks"]["db"] == "ok" and "llm_breaker" in r.json()["checks"]
    assert r.headers["x-instance"] == r.json()["instance"]
    import app.main as m
    from contextlib import contextmanager
    @contextmanager
    def broken():
        raise RuntimeError("db is gone")
        yield
    monkeypatch.setattr(m, "db", broken)
    assert c.get("/readyz").status_code == 503      # readiness reflects the DB, so the balancer stops routing here


def test_two_processes_share_state_and_replay_is_applied_once(c):
    """Same database, two 'instances' (two TestClients): the second sees the first one's action and replays it."""
    c2 = TestClient(app)
    c.post("/incidents/INC-E/analysis", headers=AGENT)
    c.post("/incidents/INC-E/attribution/accept", headers=SRE)
    p = c.post("/incidents/INC-E/plans", json={}, headers=AGENT).json()
    a = p["actions"][0]
    body = {"plan_id": p["plan_id"], "action_id": a["action_id"], "action": a["action"], "target": a["target"], "idempotency_key": "ha1"}
    assert c.post("/incidents/INC-E/actions", headers=AGENT, json=body).json()["replayed"] is False
    again = c2.post("/incidents/INC-E/actions", headers=AGENT, json=body)
    assert again.status_code == 200 and again.json()["replayed"] is True
    from app.core.store import db
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM outbox WHERE key='ha1'").fetchone()[0] == 1   # dispatched once
    import app.worker as w
    assert w.tick()["sent"] >= 1 and w.tick()["sent"] == 0


def test_M_cause_removed_symptom_persists_one_held_step_then_escalate_not_loop(c):
    c.post("/incidents/INC-M/analysis", headers=AGENT)
    c.post("/incidents/INC-M/attribution/accept", headers=SRE)
    p = c.post("/incidents/INC-M/plans", json={}, headers=AGENT).json()
    act = p["actions"][0]
    if p["incident_status"] == "AWAITING_APPROVAL":
        c.post("/incidents/INC-M/approvals", headers=PLAT, json={"plan_id": p["plan_id"], "decision": "approve"})
    body = {"plan_id": p["plan_id"], "action_id": act["action_id"], "action": act["action"], "target": act["target"], "idempotency_key": "m1"}
    assert c.post("/incidents/INC-M/actions", headers=AGENT, json=body).status_code == 200
    v = c.post("/incidents/INC-M/verification", headers=AGENT, json={}).json()
    assert v["cause_removed"] is True and v["symptom_resolved"] is False and v["recovered"] is False
    assert v["metastable"] is True and v["recommended_step"]["action"] == "shed_load" and v["recommended_step"]["repeat"] is False
    assert c.get("/incidents/INC-M", headers=SRE).json()["status"] == "PLANNING"
    assert c.post("/incidents/INC-M/closure", headers=SRE, json={}).status_code == 409        # no verified recovery
    ev = events(c, "INC-M")
    assert "cause_removed_recorded" in ev and "verification_failed" in ev and "recovery_verified" not in ev
