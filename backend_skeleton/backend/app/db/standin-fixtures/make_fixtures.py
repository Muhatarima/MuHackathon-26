"""Stand-in fixtures for CHA-BAGAN OPS AI scenarios A-H.

Follows Appendix A of the statement (compact format, 100 req/s, 5-minute window).
These are OUR stand-ins, not the organizers' files. Replace with the official
fixtures/ folder if you get it. Run:  python make_fixtures.py
"""
import json
import os

START = "2026-12-03T02:00:00+06:00"
END = "2026-12-03T02:05:00+06:00"
COLUMNS = ["timestamp", "route", "service", "outcome", "attempt_number",
           "is_canary", "mesh_rejected", "latency_ms"]
ROUTE = "/v1/payments/charge"
SVC = "payments-api"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def spread(n, k):
    """k indexes spread evenly over range(n), deterministic."""
    return {int(i * n / k) for i in range(k)} if k else set()


def rows_from(flags, n=30000):
    """flags: dict index -> (outcome, attempt, canary, rejected, latency)."""
    rows = []
    for i in range(n):
        o, a, c, r, lat = flags.get(i, ("success", 1, False, False, 40 + (i * 7) % 30))
        rows.append([i // 100, ROUTE, SVC, o, a, c, r, lat])
    return rows


def metric(n, name, labels, value):
    return {"id": f"MET-{n:03d}", "name": name, "labels": labels,
            "window_start": START, "window_end": END, "value": value}


def log(n, ts, service, level, msg, trace):
    return {"id": f"LOG-{n:03d}", "timestamp": ts, "service": service,
            "level": level, "message": msg, "trace_id": trace}


def span(n, trace, parent, service, kind, code, attrs):
    return {"id": f"SPN-{n:03d}", "trace_id": trace, "span_id": f"s{n:03d}",
            "parent_span_id": parent, "service": service, "span_kind": kind,
            "status_code": code, "attributes": attrs}


def cfg(id_, obj_kind, obj, field, prev, cur, sha, author, when, msg, emerg,
        path=None):
    return {"id": id_, "repository": "infra/mesh",
            "path": path or f"destinationrules/{obj}.yaml",
            "object_kind": obj_kind, "object_name": obj, "field": field,
            "previous_value": prev, "current_value": cur, "commit_sha": sha,
            "author": author, "committed_at": when, "message": msg,
            "is_emergency": emerg}


POOL = "trafficPolicy.connectionPool.tcp.maxConnections"
DECOY = cfg("CFG-013", "DestinationRule", "fx-rates-cache", POOL, "50", "40",
            "7be21d0", "rafi.hasan@kolapata.example", "2026-12-02T16:20:00+06:00",
            "tune fx cache pool", False)
POOL_CHANGE = cfg("CFG-014", "DestinationRule", "ledger-service", POOL, "200",
                  "20", "a41f9c2", "farhana.akter@kolapata.example",
                  "2026-12-03T02:01:00+06:00",
                  "hotfix: cap ledger upstream connections during freeze", False)


def scenario_a():
    err = spread(30000, 4260)
    flags = {i: ("error", 1, False, False, 900 + i % 200) for i in err}
    return dict(
        title="Connection pool collapsed", requirements=["R1", "R2", "R3"],
        decisions=["D1", "D2", "D3"], rows=rows_from(flags),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC}, 30000),
            metric(2, "http_requests_errors_total", {"service": SVC, "status": "503"}, 4260),
            metric(3, "upstream_cx_overflow", {"service": "ledger-service"}, 3875),
            metric(4, "upstream_rq_pending_overflow", {"service": "ledger-service"}, 5120),
            metric(5, "upstream_rq_total", {"service": "ledger-service"}, 30000),
            metric(6, "upstream_cx_overflow", {"service": "fx-rates-cache"}, 0),
            metric(7, "upstream_rq_pending_overflow", {"service": "fx-rates-cache"}, 0),
            metric(8, "request_duration_p99_ms", {"service": SVC}, 1180)],
        logs=[
            log(1, "2026-12-03T02:01:05+06:00", "payments-api", "error",
                "upstream connect error: overflow to ledger-service", "t001"),
            log(2, "2026-12-03T02:01:09+06:00", "ledger-service", "warn",
                "connection pool limit reached (max 20)", "t001"),
            log(3, "2026-12-03T02:02:00+06:00", "payments-api", "error",
                "503 upstream_reset_before_response_started", "t002")],
        spans=[
            span(1, "t001", None, "gateway-edge", "SERVER", 503, {"route": ROUTE}),
            span(2, "t001", "s001", "payments-api", "SERVER", 503, {"upstream": "ledger-service"}),
            span(3, "t001", "s002", "ledger-service", "CLIENT", 503, {"response_flags": "UO"}),
            span(4, "t003", None, "gateway-edge", "SERVER", 200, {"route": ROUTE}),
            span(5, "t003", "s004", "payments-api", "SERVER", 200, {"upstream": "kyc-service"})],
        cfgs=[DECOY, POOL_CHANGE])


def scenario_b():
    canary = spread(30000, 4080)
    steady = [i for i in range(30000) if i not in canary]
    bad = {steady[int(j * len(steady) / 181)] for j in range(181)}
    flags = {i: ("error", 1, True, False, 800) for i in canary}
    flags.update({i: ("error", 1, False, False, 700) for i in bad})
    return dict(
        title="Canary is failing", requirements=["R1", "R2"], decisions=["D1", "D2"],
        rows=rows_from(flags),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC, "rollout": "stable"}, 25920),
            metric(2, "http_requests_errors_total", {"service": SVC, "rollout": "stable"}, 181),
            metric(3, "http_requests_total", {"service": SVC, "rollout": "canary"}, 4080),
            metric(4, "http_requests_errors_total", {"service": SVC, "rollout": "canary"}, 4080),
            metric(5, "http_requests_total", {"service": SVC}, 30000),
            metric(6, "http_requests_errors_total", {"service": SVC}, 4261),
            metric(7, "rollout_canary_weight_percent", {"rollout": "payments-api"}, 13.6),
            metric(8, "request_duration_p99_ms", {"service": SVC}, 410)],
        logs=[log(1, "2026-12-03T02:01:30+06:00", "payments-api-canary", "error",
                  "canary build 2.14.0-rc1 failing 100% of requests", "t010")],
        spans=[span(1, "t010", None, "gateway-edge", "SERVER", 503, {"route": ROUTE, "canary": True}),
               span(2, "t010", "s001", "payments-api-canary", "SERVER", 503, {"build": "2.14.0-rc1"})],
        cfgs=[cfg("CFG-020", "Rollout", "payments-api", "canary.weight", "0", "13.6",
                  "c90a11e", "release-bot@kolapata.example", "2026-12-03T01:55:00+06:00",
                  "start canary 2.14.0-rc1", False, "rollouts/payments-api.yaml")])


def scenario_c():
    shed = spread(30000, 9000)
    rest = [i for i in range(30000) if i not in shed]
    bad = {rest[int(j * len(rest) / 147)] for j in range(147)}
    flags = {i: ("error", 1, False, True, 3) for i in shed}
    flags.update({i: ("error", 1, False, False, 600) for i in bad})
    return dict(
        title="Mesh is shedding", requirements=["R1", "R2"], decisions=["D1", "D2"],
        rows=rows_from(flags),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC}, 30000),
            metric(2, "http_requests_errors_total", {"service": SVC, "status": "429"}, 9000),
            metric(3, "http_requests_errors_total", {"service": SVC, "status": "503"}, 147),
            metric(4, "envoy_http_local_rate_limited", {"service": "gateway-edge"}, 9000),
            metric(5, "request_duration_p99_ms", {"service": SVC}, 95)],
        logs=[log(1, "2026-12-03T02:01:00+06:00", "gateway-edge", "warn",
                  "local rate limiter rejecting requests (429)", "t020")],
        spans=[span(1, "t020", None, "gateway-edge", "SERVER", 429,
                    {"route": ROUTE, "x-envoy-ratelimited": "true"})],
        cfgs=[cfg("CFG-030", "EnvoyFilter", "gateway-edge-ratelimit",
                  "local_rate_limit.tokens_per_fill", "100", "70", "d44b7a2",
                  "platform-bot@kolapata.example", "2026-12-03T01:50:00+06:00",
                  "tune edge limiter", False, "filters/gateway-edge-ratelimit.yaml")])


def scenario_d():
    first = spread(30000, 1200)
    rows, flags_idx = [], {}
    for i in range(30000):
        if i in first:
            rows.append([i // 100, ROUTE, SVC, "error", 1, False, False, 500])
            rows.append([i // 100, ROUTE, SVC, "error", 2, False, False, 520])
            rows.append([i // 100, ROUTE, SVC, "error", 3, False, False, 540])
        else:
            rows.append([i // 100, ROUTE, SVC, "success", 1, False, False, 40 + (i * 7) % 30])
    return dict(
        title="Retries amplified it", requirements=["R1", "R2"], decisions=["D1", "D2"],
        rows=rows,
        metrics=[
            metric(1, "upstream_rq_total", {"service": "ledger-service"}, 32400),
            metric(2, "upstream_rq_retry", {"service": "ledger-service"}, 2400),
            metric(3, "http_requests_total", {"service": SVC}, 30000),
            metric(4, "http_requests_errors_total", {"service": SVC, "status": "503"}, 1200),
            metric(5, "upstream_rq_5xx", {"service": "ledger-service"}, 3600)],
        logs=[log(1, "2026-12-03T02:01:10+06:00", "payments-api", "warn",
                  "retrying upstream request (attempt 2 of 3)", "t030")],
        spans=[span(1, "t030", None, "payments-api", "CLIENT", 503, {"attempt": 1}),
               span(2, "t030", None, "payments-api", "CLIENT", 503, {"attempt": 3})],
        cfgs=[cfg("CFG-040", "VirtualService", "payments-to-ledger", "retries.attempts",
                  "0", "2", "e12c9f0", "rafi.hasan@kolapata.example",
                  "2026-12-02T18:00:00+06:00", "enable 2 retries on 5xx", False,
                  "virtualservices/payments-to-ledger.yaml")])


def scenario_e():
    return dict(
        title="One pod crashed", requirements=["R1", "R2", "R4"], decisions=["D1", "D2"],
        rows=rows_from({}),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC}, 30000),
            metric(2, "http_requests_errors_total", {"service": SVC}, 0),
            metric(3, "kube_pod_status_ready", {"pod": "payments-api-5", "ready": "false"}, 1),
            metric(4, "kube_pod_container_restarts", {"pod": "payments-api-5"}, 7),
            metric(5, "kube_deployment_replicas_ready", {"deployment": "payments-api"}, 5),
            metric(6, "kube_deployment_replicas_desired", {"deployment": "payments-api"}, 6)],
        logs=[log(1, "2026-12-03T02:01:20+06:00", "payments-api-5", "error",
                  "CrashLoopBackOff: back-off restarting failed container", "t040")],
        spans=[span(1, "t040", None, "payments-api-5", "SERVER", 0, {"state": "CrashLoopBackOff"})],
        cfgs=[])


def scenario_f():
    err = spread(30000, 4260)
    flags = {i: ("error", 1, False, False, 900) for i in err}
    human = cfg("CFG-051", "DestinationRule", "ledger-service", POOL, "200", "20",
                "f7a30c1", "farhana.akter@kolapata.example",
                "2026-12-03T01:43:00+06:00",
                "EMERGENCY: cap ledger connections, db failover in progress", True)
    return dict(
        title="A human just changed it", requirements=["R1", "R2", "R5"],
        decisions=["D1", "D2", "D3"], rows=rows_from(flags),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC}, 30000),
            metric(2, "http_requests_errors_total", {"service": SVC, "status": "503"}, 4260),
            metric(3, "upstream_cx_overflow", {"service": "ledger-service"}, 3875)],
        logs=[log(1, "2026-12-03T01:43:10+06:00", "gitops", "info",
                  "synced infra/mesh commit f7a30c1 (author farhana.akter)", "t050")],
        spans=[span(1, "t050", None, "gateway-edge", "SERVER", 503, {"route": ROUTE}),
               span(2, "t050", "s001", "ledger-service", "CLIENT", 503, {"response_flags": "UO"})],
        cfgs=[DECOY, human])


def scenario_g():
    err = spread(30000, 4260)
    flags = {i: ("error", 1, False, False, 900) for i in err}
    return dict(
        title="A self-healing controller fights back", requirements=["R1", "R5"],
        decisions=["D3"], rows=rows_from(flags),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC}, 30000),
            metric(2, "http_requests_errors_total", {"service": SVC, "status": "503"}, 4260),
            metric(3, "upstream_cx_overflow", {"service": "ledger-service"}, 3875),
            metric(4, "gitops_selfheal_reverts_total", {"path": "infra/mesh"}, 2)],
        logs=[log(1, "2026-12-03T02:03:00+06:00", "gitops", "info",
                  "self-heal enabled on infra/mesh; out-of-band change detected", "t060"),
              log(2, "2026-12-03T02:03:28+06:00", "gitops", "warn",
                  "reverted DestinationRule/ledger-service within 30s", "t060")],
        spans=[span(1, "t060", None, "gateway-edge", "SERVER", 503, {"route": ROUTE}),
               span(2, "t060", "s001", "gitops", "INTERNAL", 0, {"action": "self-heal-revert"})],
        cfgs=[POOL_CHANGE],
        extra={"controllers": [{"name": "gitops-sync", "path": "infra/mesh",
                                "self_heal": True, "revert_after_seconds": 30}]})


def scenario_h():
    flags = {i: ("error", 1, False, False, 5000) for i in range(30000)}
    return dict(
        title="The remediation fails", requirements=["R1", "R5", "R6"],
        decisions=["D3"], rows=rows_from(flags),
        metrics=[
            metric(1, "http_requests_total", {"service": SVC}, 30000),
            metric(2, "http_requests_errors_total", {"service": SVC, "status": "503"}, 30000),
            metric(3, "upstream_cx_overflow", {"service": "ledger-service"}, 29000),
            metric(4, "kube_deployment_replicas_ready", {"deployment": "ledger-service"}, 0),
            metric(5, "request_duration_p99_ms", {"service": SVC}, 5000)],
        logs=[log(1, "2026-12-03T02:01:00+06:00", "ledger-service", "error",
                  "prior revision 9d2e5b7 also fails: invalid pool config", "t070"),
              log(2, "2026-12-03T02:03:00+06:00", "payments-api", "error",
                  "all upstream calls failing", "t070")],
        spans=[span(1, "t070", None, "gateway-edge", "SERVER", 503, {"route": ROUTE}),
               span(2, "t070", "s001", "ledger-service", "CLIENT", 503, {"response_flags": "UH"})],
        cfgs=[cfg("CFG-080", "DestinationRule", "ledger-service", POOL, "0", "20",
                  "b83f1aa", "farhana.akter@kolapata.example",
                  "2026-12-03T02:00:30+06:00", "update ledger pool", False)])


SCENARIOS = {"A": scenario_a, "B": scenario_b, "C": scenario_c, "D": scenario_d,
             "E": scenario_e, "F": scenario_f, "G": scenario_g, "H": scenario_h}


def main():
    os.makedirs(OUT, exist_ok=True)
    index = []
    for sid, fn in SCENARIOS.items():
        s = fn()
        doc = {
            "scenario": sid, "title": s["title"], "standin": True,
            "window": {"start": START, "end": END, "rate_per_second": 100},
            "notes": ["id is derived: REQ- + one-based row position, 5 digits",
                      "timestamp is seconds after window.start",
                      "STAND-IN data written by our team, not the organizers' fixture"],
            "request_observations": {"columns": COLUMNS, "rows": s["rows"]},
            "metric_series": s["metrics"], "log_lines": s["logs"],
            "trace_spans": s["spans"], "config_revisions": s["cfgs"]}
        doc.update(s.get("extra", {}))
        fname = f"scenario-{sid}.compact.json"
        with open(os.path.join(OUT, fname), "w", encoding="utf-8") as fh:
            json.dump(doc, fh, separators=(",", ":"))
        index.append({"id": sid, "title": s["title"], "file": fname,
                      "requirements": s["requirements"], "decisions": s["decisions"],
                      "counts": {"request_observations": len(s["rows"]),
                                 "metric_series": len(s["metrics"]),
                                 "log_lines": len(s["logs"]),
                                 "trace_spans": len(s["spans"]),
                                 "config_revisions": len(s["cfgs"])}})
    with open(os.path.join(OUT, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"standin": True, "scenarios": index}, fh, indent=2)
    print("wrote", len(index), "scenarios to", OUT)


if __name__ == "__main__":
    main()
