from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app

app.dependency_overrides[get_current_user] = lambda: object()
client = TestClient(app, headers={"X-User": "sre-demo"})


def test_list_incidents_has_baseline_and_advanced():
    r = client.get("/incidents")
    assert r.status_code == 200
    assert [i["id"] for i in r.json()] == [f"INC-{c}" for c in "ABCDEFGHIJKLMNOPQR"]


def test_suspects_for_a_puts_ledger_first():
    r = client.get("/incidents/INC-A/suspects")
    assert r.status_code == 200
    top = r.json()[0]
    assert top["change_id"] == "CFG-014"
    assert top["object"] == "ledger-service"
    assert top["score"] == 90


def test_no_strong_suspect_means_no_notification():
    r = client.post("/incidents/INC-C/notifications")
    assert r.json()["notified"] is False


def test_unknown_incident_is_404():
    assert client.get("/incidents/INC-Z").status_code == 404
    

def test_indicator_for_b_excludes_the_canary():
    body = client.get("/incidents/INC-B/indicator").json()
    assert body["indicator"]["removed"]["canary"] == 4242
    assert body["indicator"]["failed"] == 18
    assert body["ladder"]["page"] is False
