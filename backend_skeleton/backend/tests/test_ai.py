import os, tempfile
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.agent import ai_reasoner
from app.core.store import reset_db

SRE, AGENT, OWN = ({"X-User": u} for u in ("sre-demo", "auto-agent", "owner-demo"))


@pytest.fixture()
def c():
    with TestClient(app) as client:
        reset_db()
        yield client


def fake(support="supported", extra_bad=True):
    def _call(payload):
        out = {
            "log_findings": [{"log_id": "LOG-002", "failure_mode": "connection_pool_overflow", "rationale": "pool limit"}],
            "change_assessments": [{"change_id": "CFG-014", "intent": "cap connections for a freeze",
                                    "support": support, "reasoning": "200 -> 20 matches pool overflow"}],
            "trace_origin": {"trace_id": "t001", "origin_service": "ledger-service", "span_id": "SPN-003",
                             "reasoning": "client span 503 UO"},
            "narrative": "Cap lowered, pool overflowed, caller saw 503.", "unknowns": ["freeze approval unknown"],
        }
        if extra_bad:
            out["change_assessments"].append({"change_id": "CFG-999", "intent": "x", "support": "supported", "reasoning": "x"})
        return out
    return _call


def test_unavailable_keeps_workflow_and_input(c, monkeypatch):
    def boom(_): raise ai_reasoner.AIUnavailable("down")
    monkeypatch.setattr(ai_reasoner, "_call_model", boom)
    r = c.post("/incidents/INC-A/analysis", headers=AGENT)
    assert r.status_code == 200 and r.json()["ai"]["status"] == "unavailable"
    assert r.json()["proposed_cause"]["object_name"] == "ledger-service"   # rules still work
    r = c.post("/incidents/INC-A/ai-analysis", headers=AGENT)
    assert r.status_code == 503 and r.json()["error"] == "AI_UNAVAILABLE"
    g = c.get("/incidents/INC-A/ai-analysis", headers=SRE).json()
    assert g["status"] == "unavailable" and g["input"]["logs"]            # input preserved


def test_invented_ids_dropped_and_ai_moves_score(c, monkeypatch):
    monkeypatch.setattr(ai_reasoner, "_call_model", fake())
    r = c.post("/incidents/INC-A/analysis", headers=AGENT).json()
    f = r["ai"]["findings"]
    assert [a["change_id"] for a in f["change_assessments"]] == ["CFG-014"]
    assert any("CFG-999" in x or "dropped" in x for x in f["unknowns"])
    assert f["trace_origin"]["owner"] is None or isinstance(f["trace_origin"]["owner"], str)
    assert r["proposed_cause"]["evidence"]["ai_span"] == "SPN-003"
    assert any("AI reading" in x for x in r["proposed_cause"]["reasons"])


def test_contradicted_cause_is_flagged_not_hidden(c, monkeypatch):
    monkeypatch.setattr(ai_reasoner, "_call_model", fake("contradicted", extra_bad=False))
    r = c.post("/incidents/INC-A/analysis", headers=AGENT).json()
    cause = r["proposed_cause"]               # rules still clear the bar; the operator sees the disagreement
    assert cause["ai_disagrees"] is True
    assert any("contradicted" in x for x in cause["reasons"])


def test_needs_manual_review_when_nothing_usable(c, monkeypatch):
    monkeypatch.setattr(ai_reasoner, "_call_model", lambda p: {"narrative": "", "unknowns": []})
    r = c.post("/incidents/INC-A/analysis", headers=AGENT).json()
    assert r["ai"]["status"] == "needs_manual_review"
    assert r["proposed_cause"]["object_name"] == "ledger-service"
    inc = c.get("/incidents/INC-A", headers=SRE).json()
    assert inc["status"] == "NEEDS_REVIEW"                       # input kept, human decides
    assert c.get("/incidents/INC-A/ai-analysis", headers=SRE).json()["input"]["logs"]
    # the operator resumes, then the normal flow continues
    assert c.patch("/incidents/INC-A", json={"status": "ATTRIBUTING"}, headers=SRE).status_code == 200
    assert c.post("/incidents/INC-A/attribution/accept", headers=SRE).status_code == 200


def test_narrative_endpoint_links_evidence_and_503(c, monkeypatch):
    monkeypatch.setattr(ai_reasoner, "_call_model", fake(extra_bad=False))
    r = c.post("/incidents/INC-A/narrative", headers=SRE).json()
    assert r["narrative"] and r["unknowns"] and "LOG-002" in r["evidence"]["logs"] and r["evidence"]["spans"] == ["SPN-003"]
    def boom(_): raise ai_reasoner.AIUnavailable("down")
    monkeypatch.setattr(ai_reasoner, "_call_model", boom)
    r = c.post("/incidents/INC-A/narrative", headers=SRE)
    assert r.status_code == 503 and r.json()["error"] == "AI_UNAVAILABLE"


def test_correction_recorded_and_permissioned(c, monkeypatch):
    monkeypatch.setattr(ai_reasoner, "_call_model", fake())
    c.post("/incidents/INC-A/analysis", headers=AGENT)
    body = {"target": "change_assessment:CFG-014", "original": "supported", "corrected": "weak", "reason": "freeze was approved"}
    assert c.post("/incidents/INC-A/ai-corrections", json=body, headers={"X-User": "manager-demo"}).status_code == 403
    assert c.post("/incidents/INC-A/ai-corrections", json=body, headers=OWN).status_code == 200
    g = c.get("/incidents/INC-A/ai-analysis", headers=SRE).json()
    assert g["corrections"][0]["corrected"] == "weak" and g["findings"]["change_assessments"][0]["support"] == "supported"
    hist = c.get("/incidents/INC-A", headers=SRE).json()["history"]
    assert "ai_correction_recorded" in [h["event_type"] for h in hist]
