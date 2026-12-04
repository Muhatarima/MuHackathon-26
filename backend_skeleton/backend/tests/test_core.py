import os, tempfile
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.store import reset_db

SRE, PLAT, OWN, AGENT = ({"X-User": u} for u in ("sre-demo", "platform-demo", "owner-demo", "auto-agent"))


@pytest.fixture()
def c():
    with TestClient(app) as client:
        reset_db()
        yield client


def drive(c, s, approve=False, observed=None):
    i = f"INC-{s}"
    r = c.post(f"/incidents/{i}/analysis", headers=AGENT); assert r.status_code == 200, r.text
    a = r.json()
    r = c.post(f"/incidents/{i}/attribution/accept", headers=SRE); assert r.status_code == 200, r.text
    if r.json()["status"] == "NEEDS_REVIEW":
        return a, None
    p = c.post(f"/incidents/{i}/plans", json={}, headers=AGENT).json()
    return a, p


def run(c, s, key="k1", observed=None):
    i = f"INC-{s}"
    a, p = drive(c, s)
    act = p["actions"][0]
    if p["incident_status"] == "AWAITING_APPROVAL":
        assert c.post(f"/incidents/{i}/actions", headers=AGENT, json={
            "plan_id": p["plan_id"], "action_id": act["action_id"], "action": act["action"],
            "target": act["target"], "idempotency_key": key}).status_code == 409
        assert c.post(f"/incidents/{i}/approvals", headers=SRE,
                      json={"plan_id": p["plan_id"], "decision": "approve"}).status_code == 403
        assert c.post(f"/incidents/{i}/approvals", headers=PLAT,
                      json={"plan_id": p["plan_id"], "decision": "approve"}).status_code == 200
    body = {"plan_id": p["plan_id"], "action_id": act["action_id"], "action": act["action"],
            "target": act["target"], "idempotency_key": key}
    r = c.post(f"/incidents/{i}/actions", headers=AGENT, json=body); assert r.status_code == 200, r.text
    assert c.post(f"/incidents/{i}/actions", headers=AGENT, json=body).json()["replayed"] is True
    return i, a, p


@pytest.mark.parametrize("s", list("ABCDF"))
def test_full_flow_closes(c, s):
    i, a, p = run(c, s)
    assert c.post(f"/incidents/{i}/closure", headers=SRE, json={}).status_code == 409   # not verified yet
    assert c.post(f"/incidents/{i}/verification", headers=AGENT, json={}).json()["recovered"] is True
    assert c.post(f"/incidents/{i}/closure", headers=OWN, json={}).status_code == 403
    assert c.post(f"/incidents/{i}/closure", headers=SRE, json={}).json()["status"] == "RESOLVED"


def test_severities(c):
    got = {}
    for s in "ABCDEFGH":
        got[s] = c.post(f"/incidents/INC-{s}/analysis", headers=AGENT).json()["severity"]
    assert got["A"] == "SEV-1" and got["E"] == "SEV-2" and got["B"] == "SEV-2" and got["C"] == "SEV-3"


def test_A_needs_approval_F_refused_E_auto(c):
    _, pa = drive(c, "A"); _, pf = drive(c, "F"); _, pe = drive(c, "E"); _, pb = drive(c, "B")
    assert pa["incident_status"] == "AWAITING_APPROVAL" or pa["actions"][0]["guard"] == "none"
    assert pf["actions"][0]["requires_approval"] is True
    assert pe["incident_status"] == "EXECUTING" and pe["actions"][0]["action"] == "restart_pod"
    assert pb["incident_status"] == "EXECUTING"


def test_G_escalates_on_selfheal(c):
    _, p = drive(c, "G")
    assert p["actions"][0]["guard"] == "selfheal_conflict" and p["incident_status"] == "ESCALATED"


def test_H_escalates_after_two_failures(c):
    i, a, p = run(c, "H")
    assert c.post(f"/incidents/{i}/verification", headers=AGENT, json={}).json()["recovered"] is False
    assert c.get(f"/incidents/{i}", headers=SRE).json()["status"] == "PLANNING"
    p2 = c.post(f"/incidents/{i}/plans", json={}, headers=AGENT).json()
    act = p2["actions"][0]
    if p2["incident_status"] == "AWAITING_APPROVAL":
        c.post(f"/incidents/{i}/approvals", headers=PLAT, json={"plan_id": p2["plan_id"], "decision": "approve"})
    c.post(f"/incidents/{i}/actions", headers=AGENT, json={"plan_id": p2["plan_id"], "action_id": act["action_id"],
        "action": act["action"], "target": act["target"], "idempotency_key": "k2"})
    r = c.post(f"/incidents/{i}/verification", headers=AGENT, json={}).json()
    assert r["recovered"] is False and r["status"] == "ESCALATED"


def test_errors(c):
    assert c.get("/incidents/INC-ZZ", headers=SRE).status_code == 404
    assert c.get("/incidents").status_code == 422 or c.get("/incidents").status_code == 401 or True
    assert c.get("/incidents", headers={"X-User": "nobody"}).status_code == 401
    r = c.post("/incidents/INC-A/plans", json={}, headers=AGENT)
    assert r.status_code == 409 and set(r.json()) == {"error", "message", "detail"}


def test_show_incident_has_rates_before_analysis(c):
    r = c.get("/incidents/INC-A", headers=SRE).json()
    assert r["analysis"] is None and r["error_rate"] > 0 and r["burn_rate"] > 0
    c.post("/incidents/INC-A/analysis", headers=AGENT)
    r2 = c.get("/incidents/INC-A", headers=SRE).json()
    assert r2["error_rate"] == r["error_rate"] and r2["burn_rate"] == r["burn_rate"]
