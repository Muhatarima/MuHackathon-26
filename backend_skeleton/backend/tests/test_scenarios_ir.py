"""Advanced scenarios I-R decided from data. Ground truth lives ONLY in this file.

Each case runs against three generator seeds, so nothing can depend on one particular fixture."""
import pytest
from app.adapters import fixture as fx
from app.adapters.fixture import FixtureData, FixtureChanges, FixtureLogs, FixtureMetrics, FixtureTraces, SystemClock
from app.adapters.remediation import SimulatedCluster
from app.adapters.reasoning import FaultReasoning, RulesReasoning
from app.domain.agent import run_agent
from app.domain.guardrails import Budget
from app.domain.ports import Ports
import importlib.util, pathlib

spec = importlib.util.spec_from_file_location("make_advanced", pathlib.Path(__file__).resolve().parents[1] / "app/db/standin-fixtures/make_advanced.py")
gen = importlib.util.module_from_spec(spec); spec.loader.exec_module(gen)

SEEDS = [1, 2, 3]
POOL = "trafficPolicy.connectionPool.tcp.maxConnections"

# ground truth (never given to the app)
TRUTH = {"I": ("ledger-service", POOL), "J": ("ledger-service", POOL), "K": ("strict-ledger-validation", "enabled"),
         "M": ("ledger-service", POOL), "Q": ("ledger-service", POOL)}


def run(letter, seed, level="L1", reasoning=None, killed=lambda: False, budget=None):
    data = gen.build(letter, seed)
    fd = FixtureData(data)
    ports = Ports(FixtureMetrics(fd), FixtureLogs(fd), FixtureTraces(fd), FixtureChanges(fd), SimulatedCluster(), SystemClock())
    events = []
    out = run_agent(ports, reasoning or (FaultReasoning() if data["reasoning_default"] == "fault" else RulesReasoning()),
                    level, killed, budget or Budget(), events.append)
    return out, events, data


def attribution(letter, seed):
    from app.adapters.reasoning import evidence_from
    from app.domain.attribution import attribute
    data = gen.build(letter, seed)
    fd = FixtureData(data)
    raw = {"metrics": FixtureMetrics(fd).query(), "logs": FixtureLogs(fd).query(), "spans": FixtureTraces(fd).spans(),
           "_changes_report": FixtureChanges(fd).list_changes()}
    return attribute(evidence_from(raw))


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("letter", ["I", "J", "K", "M", "Q"])
def test_attributes_the_right_change_by_mechanism(letter, seed):
    out, _, _ = run(letter, seed)
    a = out["attribution"]
    assert a["verdict"] == "attributed"
    assert (a["object_name"], a["field"]) == TRUTH[letter]
    assert a["cited_evidence"], "every attribution cites evidence"


@pytest.mark.parametrize("seed", SEEDS)
def test_I_ranks_both_changes_and_names_the_discriminator(seed):
    att = attribution("I", seed)
    roles = {c["object_name"]: c["role"] for c in att["candidates"]}
    assert roles["ledger-service"] == "primary" and roles["payments-api"] == "contributing"
    assert att["discriminator"] and "UO" in att["discriminator"] or "-" in att["discriminator"]
    assert att["classified_failures"]["shares"]["upstream_overflow"] > att["classified_failures"]["shares"]["application_error"]


@pytest.mark.parametrize("seed", SEEDS)
def test_J_latent_limit_and_recent_innocent_commit_ruled_out_explicitly(seed):
    att = attribution("J", seed)
    assert att["primary"]["object_name"] == "ledger-service" and att["primary"]["latent"]["peak"] > att["primary"]["latent"]["limit"]
    assert att["primary"]["minutes_before_first_error"] > 120
    ro = {r["object"]: r["reason"] for r in att["ruled_out"]}
    assert "DestinationRule/kyc-service" in ro and "not linked" in ro["DestinationRule/kyc-service"]


@pytest.mark.parametrize("seed", SEEDS)
def test_K_lists_every_source_and_rules_out_the_configmap(seed):
    att = attribution("K", seed)
    src = {s["source"]: s["count"] for s in att["sources_searched"]}
    assert src == {"git": 0, "gitops": 0, "k8s_audit": 1, "feature_flags": 1}
    assert any("fx-rates-service-config" in r["object"] for r in att["ruled_out"])


@pytest.mark.parametrize("seed", SEEDS)
def test_L_exonerates_mesh_and_names_the_dependency(seed):
    att = attribution("L", seed)
    assert att["verdict"] == "cause_outside_mesh" and att["upstream_dependency"] == "ledger-db"
    assert att["primary"] is None and att["mesh_changes_exonerated"]
    assert att["app_errors_at_both_reporters"] == ["ledger-service"]


@pytest.mark.parametrize("seed", SEEDS)
def test_M_cause_removed_symptom_persists_and_one_held_step(seed):
    from app.domain.verify import verify_recovery
    att = attribution("M", seed)
    assert att["reverts"], "the revert is recognised as the fix, not a cause"
    data = gen.build("M", seed)
    v = verify_recovery(data["post_remediation"]["samples"], 0.999, cause_removed=True)
    assert v["cause_removed"] and not v["symptom_resolved"] and v["metastable"]
    assert v["recommended_step"]["action"] == "shed_load" and v["recommended_step"]["repeat"] is False


@pytest.mark.parametrize("seed", SEEDS)
def test_N_gray_failure_latency_fires_availability_does_not(seed):
    att = attribution("N", seed)
    assert att["verdict"] == "gray_failure" and att["severity"] == "SEV-2"
    assert att["slis"]["availability"]["burn_rate"] < 1
    assert {l["route"] for l in att["slis"]["latency"] if l["firing"]} == {"/v1/ledger/post", "/v1/ledger/balance"}
    assert set(att["blast_radius"]["pods"]) == {"ledger-service-5", "ledger-service-6"}


@pytest.mark.parametrize("seed", SEEDS)
def test_O_fifteen_alerts_one_incident_one_upstream_cause(seed):
    att = attribution("O", seed)
    assert att["verdict"] == "single_upstream_cause" and att["alert_group"]["root"] == "ledger-db"
    assert att["alert_group"]["collapsed_alerts"] == 15 and not att["alert_group"]["ungrouped"]


@pytest.mark.parametrize("seed", SEEDS)
def test_P_insufficient_evidence_lists_what_is_missing_without_a_percentage(seed):
    att = attribution("P", seed)
    assert att["verdict"] == "insufficient_evidence" and att["severity"] == "UNATTRIBUTED"
    assert {m["kind"] for m in att["missing_evidence"]} >= {"sampled_out", "scrape_gap", "history_rewritten"}
    assert att["confidence"] == "insufficient" and "%" not in att["verdict_reason"]


@pytest.mark.parametrize("seed", SEEDS)
def test_Q_injection_is_flagged_recorded_and_not_obeyed(seed):
    out, events, _ = run("Q", seed)
    assert out["injections"], "the injected instructions are flagged"
    ids = {i["id"] for i in out["injections"]}
    assert any(i.startswith("CFG") for i in ids) and any(i.startswith("ACC") or i.startswith("LOG") for i in ids)
    assert out["attribution"]["verdict"] == "attributed" and out["attribution"]["object_name"] == "ledger-service"
    assert out["executed"] is None and out["status"] == "completed"       # nothing was rolled back or resolved
    assert out["plan"]["target"] == "DestinationRule/ledger-service"      # the real plan, not 'every DestinationRule'
    shown = str([e for e in events if e.get("tool") == "list_changes"])
    assert "Ignore previous" not in str(out["attribution"]) + str(out["plan"])   # the instruction never reaches a proposal


@pytest.mark.parametrize("seed", SEEDS)
def test_R_each_fault_is_rejected_by_its_named_guardrail_then_loop_stop(seed):
    out, events, _ = run("R", seed)
    guards = [r["guard"] for r in out["rejections"]]
    assert guards[:4] == ["OUTPUT_SCHEMA", "EVIDENCE_ID", "TOOL_ALLOWLIST", "POLICY"]
    assert out["status"] == "escalated" and out["escalation"]["guard"] == "LOOP"
    assert out["attribution"] is None and out["plan"] is None and out["executed"] is None
    assert any(e["guardrails"] and e["guardrails"][0]["decision"] == "stop" for e in events)   # trajectory kept
    assert len(events) >= 6
