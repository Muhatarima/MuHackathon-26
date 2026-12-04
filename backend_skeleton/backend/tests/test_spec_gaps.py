import os, tempfile
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t2.db")
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.store import reset_db
from app.agent.indicator import report, window_info

SRE, PLAT, MGR = ({"X-User": u} for u in ("sre-demo", "platform-demo", "manager-demo"))


@pytest.fixture()
def c():
    with TestClient(app) as client:
        reset_db()
        yield client


@pytest.mark.parametrize("s", list("ABCDEFGH"))
def test_indicator_agrees_across_rows_and_metrics(s):
    r = report(s)
    assert r["paths_agree"], (s, r["error_rate"], r["from_metrics"])
    assert r["window"]["rate_per_second"] == 100 and r["window"]["seconds"] == 300


def test_canary_and_shed_reported_alongside():
    assert report("B")["canary_health"] == {"requests": 4242, "failed": 4242}
    assert report("C")["shed_rate"] == 0.3


def test_window_comes_from_fixture():
    assert window_info("A")["end"].endswith("02:10:00+06:00")


def test_manager_budget_and_stages(c):
    b = c.get("/budget", headers=MGR).json()
    assert 0 <= b["remaining"] <= 1 and len(b["incidents"]) == 18
    inc = c.get("/incidents/INC-A", headers=MGR).json()
    assert [s["stage"] for s in inc["stages"]][0] == "Collect" and len(inc["stages"]) == 8
    assert inc["data_mode"] == "normal"


def test_collector_outage_degraded_and_no_double_count(c):
    first = c.post("/collector/ingest/A", headers=SRE).json()
    assert first["stored"] > 0
    assert c.post("/collector/ingest/A", headers=SRE).json()["stored"] == 0   # redelivery ignored
    assert c.post("/collector/outage", json={"seconds": 90}, headers=SRE).json()["mode"] == "degraded"
    assert c.get("/incidents/INC-A", headers=MGR).json()["data_mode"] == "degraded"
    assert c.post("/collector/ingest/B", headers=SRE).json()["stored"] == 0   # buffered, not stored
    before = c.get("/collector/status", headers=SRE).json()["ingested"]
    rec = c.post("/collector/recover", headers=SRE).json()
    assert rec["mode"] == "normal" and rec["duplicates_ignored"] >= first["stored"]
    after = c.get("/collector/status", headers=SRE).json()["ingested"]
    # A was already counted; replay adds everything else exactly once.
    assert after["metric"] > before["metric"]
    again = c.post("/collector/recover", headers=SRE).json()
    assert again["replayed_late"] == 0


def test_collector_needs_permission(c):
    assert c.post("/collector/outage", json={"seconds": 90}, headers=MGR).status_code == 403


def test_learn_stage_recorded_on_close(c):
    A = {"X-User": "auto-agent"}
    i = "INC-A"
    c.post(f"/incidents/{i}/analysis", headers=A)
    c.post(f"/incidents/{i}/attribution/accept", headers=SRE)
    p = c.post(f"/incidents/{i}/plans", json={}, headers=A).json()
    act = p["actions"][0]
    if p["incident_status"] == "AWAITING_APPROVAL":
        c.post(f"/incidents/{i}/approvals", headers=PLAT, json={"plan_id": p["plan_id"], "decision": "approve"})
    c.post(f"/incidents/{i}/actions", headers=A, json={"plan_id": p["plan_id"], "action_id": act["action_id"],
           "action": act["action"], "target": act["target"], "idempotency_key": "k"})
    c.post(f"/incidents/{i}/verification", headers=A, json={"observed_error_rate": 0.0005})
    c.post(f"/incidents/{i}/closure", headers=SRE, json={})
    events = [h["event_type"] for h in c.get(f"/incidents/{i}", headers=SRE).json()["history"]]
    assert "incident_resolved" in events and "lesson_recorded" in events
