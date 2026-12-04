"""Errata readings (corrected fixtures) and the label/flag translation layer."""
import json
from datetime import datetime
from app.agent.changes import FIXTURES, FIXTURE_SET
from app.agent.indicator import report, load_fixture
from app.domain.acl import normalise_service, parse_access_log, classify_status


def test_corrected_set_is_the_default_and_declared():
    assert FIXTURE_SET == "corrected" and load_fixture("A")["reading"] == "corrected"


def test_canary_case_reading():
    r = report("B")
    assert r["canary_health"] == {"requests": 4242, "failed": 4242}
    assert r["failed"] == 18 and r["counted"] == 25758 and round(r["burn_rate"], 1) == 0.7
    assert r["raw_error_rate"] == 0.142           # 4,260 of 30,000 when nothing is excluded


def test_retry_case_reading():
    d = load_fixture("D")
    rows = d["request_observations"]["rows"]
    assert len(rows) == 32400 and sum(1 for r in rows if r[3] == "error") == 3600
    assert round(3600 / 32400, 3) == 0.111


def test_pool_commit_modelled_with_both_fields_and_three_times():
    revs = [r for r in load_fixture("A")["config_revisions"] if r["object_name"] == "ledger-service"]
    assert {r["field"].split(".")[-1] for r in revs} == {"maxConnections", "http1MaxPendingRequests"}
    assert len({r["commit_sha"] for r in revs}) == 1
    for r in revs:   # commit, merge and sync are separate, and the sync precedes the first error
        c, m, s = (datetime.fromisoformat(r[k]) for k in ("committed_at", "merged_at", "synced_at"))
        assert c < m < s < datetime.fromisoformat(load_fixture("A")["window"]["start"])


def test_cx_overflow_fires_first_and_pending_counts_the_503s():
    m = {x["name"]: x for x in load_fixture("A")["metric_series"] if x["labels"]["service"] == "ledger-service"}
    assert m["upstream_cx_overflow"]["first_nonzero_at"] < m["upstream_rq_pending_overflow"]["first_nonzero_at"]
    errs = next(x["value"] for x in load_fixture("A")["metric_series"] if x["name"] == "http_requests_errors_total")
    assert m["upstream_rq_pending_overflow"]["value"] == errs == 4260


def test_h_recovery_comes_from_data_not_the_letter():
    from app.core.logic import recovery_error_rate
    assert recovery_error_rate("H", None) == 1.0 and recovery_error_rate("A", None) < 0.001


def test_label_normalisation_and_text_access_log():
    assert normalise_service("FX-Rates_Cache") == normalise_service("fx_rates_cache") == "fx-rates-cache"
    line = load_fixture("A")["access_logs"][0]["text"]
    e = parse_access_log(line)
    assert e["status"] == 503 and e["response_flags"] == "UO" and e["reporter"] == "payments-api"
    assert classify_status(e)["mechanism"] == "upstream_overflow"
    assert parse_access_log('{"json": "not the default istio format"}') is None
