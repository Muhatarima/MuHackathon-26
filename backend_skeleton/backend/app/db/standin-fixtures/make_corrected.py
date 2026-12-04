"""Corrected fixtures (errata readings) derived from the stand-in set. Run: python make_corrected.py [seed]

Differences from fixtures/ (documented in docs/DESIGN.md, "Which reading is used"):
  * window shifted to 02:05-02:10 so a 02:01 commit that syncs at 02:03 precedes the first error;
  * B: 4,242 failing canary requests + 18 of 25,758 stable = 4,260 of 30,000; edge burn 0.7x;
  * pool commits also lowered http1MaxPendingRequests (sibling revision, same commit);
  * upstream_cx_overflow fires first (queueing); upstream_rq_pending_overflow counts the 503s;
  * every revision has commit, merge and sync times; logs carry Envoy-style TEXT access lines with flags;
  * H carries post_remediation data (the rollback does not recover it) instead of the code knowing the letter.
"""
import copy
import json
import os
import random
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
SRC, OUT = os.path.join(HERE, "fixtures"), os.path.join(HERE, "fixtures", "corrected")
SHIFT = timedelta(minutes=5)
POOL = "trafficPolicy.connectionPool.tcp.maxConnections"
PENDING = "trafficPolicy.connectionPool.http.http1MaxPendingRequests"
COLS = ["timestamp", "route", "service", "outcome", "attempt_number", "is_canary", "mesh_rejected", "latency_ms"]
ROUTE = "/v1/payments/charge"


def shift(ts: str) -> str:
    return (datetime.fromisoformat(ts) + SHIFT).isoformat()


def access_line(ts, status, flags, req, trace, reporter, dst):
    return (f'[{ts}] "POST {ROUTE} HTTP/1.1" {status} {flags} req={req} trace={trace} '
            f'reporter={reporter} dst={dst}')


def build_access_logs(d, rng, n=24):
    """Text access lines drawn from the error rows, so flags agree with the counts."""
    start = datetime.fromisoformat(d["window"]["start"])
    errors = [i for i, r in enumerate(d["request_observations"]["rows"]) if r[3] == "error"]
    pool = any(m["name"] in ("upstream_cx_overflow", "upstream_rq_pending_overflow") for m in d["metric_series"])
    out = []
    for k, i in enumerate(rng.sample(errors, min(n, len(errors)))):
        row = d["request_observations"]["rows"][i]
        ts = (start + timedelta(seconds=row[0], milliseconds=rng.randint(0, 999))).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "+06:00"
        if row[5]:                      # canary build failing
            line = access_line(ts, 503, "-", f"REQ-{i + 1:05d}", f"c{k:03d}", "payments-api-canary", "payments-api-canary")
        elif pool:                      # client-side pool breaker: UO at the caller's sidecar
            line = access_line(ts, 503, "UO", f"REQ-{i + 1:05d}", f"c{k:03d}", "payments-api", "ledger-service")
        else:
            line = access_line(ts, 503, "UF", f"REQ-{i + 1:05d}", f"c{k:03d}", "payments-api", "ledger-service")
        out.append({"id": f"ACC-{k + 1:03d}", "text": line})
    return out


def build_b(d):
    rows = [[i // 100, ROUTE, "payments-api", "success", 1, False, False, 40 + (i * 7) % 30] for i in range(30000)]
    canary = set(range(0, 30000, 30000 // 4242))
    canary = set(sorted(canary)[:4242])
    stable = [i for i in range(30000) if i not in canary]
    bad_stable = {stable[int(j * len(stable) / 18)] for j in range(18)}
    for i in range(30000):
        if i in canary:
            rows[i][3], rows[i][5], rows[i][7] = "error", True, 800
        elif i in bad_stable:
            rows[i][3] = "error"
    d["request_observations"]["rows"] = rows
    by = {m["id"]: m for m in d["metric_series"]}
    vals = {"MET-001": 25758, "MET-002": 18, "MET-003": 4242, "MET-004": 4242, "MET-006": 4260}
    for k, v in vals.items():
        by[k]["value"] = v
    for l in d["log_lines"]:
        l["message"] = l["message"]  # canary text unchanged


def transform(letter: str, seed: int) -> dict:
    d = json.load(open(os.path.join(SRC, f"scenario-{letter}.compact.json"), encoding="utf-8"))
    d = copy.deepcopy(d)
    rng = random.Random(f"{seed}-{letter}")
    d["standin"] = False
    d["reading"] = "corrected"
    d["window"]["start"], d["window"]["end"] = shift(d["window"]["start"]), shift(d["window"]["end"])
    for m in d["metric_series"]:
        m["window_start"], m["window_end"] = shift(m["window_start"]), shift(m["window_end"])
    for l in d["log_lines"]:
        l["timestamp"] = shift(l["timestamp"])
    if letter == "B":
        build_b(d)
    ws = datetime.fromisoformat(d["window"]["start"])
    for m in d["metric_series"]:
        if m["name"] == "upstream_cx_overflow":
            m["first_nonzero_at"] = (ws + timedelta(seconds=4)).isoformat()      # queueing starts first
        if m["name"] == "upstream_rq_pending_overflow":
            errs = next(x["value"] for x in d["metric_series"] if x["name"] == "http_requests_errors_total")
            m["value"] = errs                                                    # counts the 503s (flag UO)
            m["first_nonzero_at"] = (ws + timedelta(seconds=40)).isoformat()
    # label drift the platform must normalise (decoy-safe: zero overflow)
    d["metric_series"].append({"id": f"MET-{len(d['metric_series']) + 1:03d}", "name": "upstream_cx_overflow",
                               "labels": {"service": "FX-Rates_Cache"}, "window_start": d["window"]["start"],
                               "window_end": d["window"]["end"], "value": 0})
    revs = []
    for r in d["config_revisions"]:
        c = datetime.fromisoformat(r["committed_at"])
        r["merged_at"] = (c + timedelta(seconds=60)).isoformat()
        r["synced_at"] = (c + timedelta(seconds=150)).isoformat()
        revs.append(r)
        if r["field"] == POOL and r["object_name"] == "ledger-service":
            sib = dict(r, id=r["id"] + "-P", field=PENDING, previous_value="1024", current_value="10")
            revs.append(sib)
    d["config_revisions"] = revs
    if d["request_observations"]["rows"] and any(r[3] == "error" for r in d["request_observations"]["rows"]):
        d["access_logs"] = build_access_logs(d, rng)
    if letter == "H":
        d["post_remediation"] = {"error_rate": 1.0, "note": "the rollback does not restore capacity"}
    d["notes"] = d["notes"][:2] + ["CORRECTED reading: see docs/DESIGN.md"]
    return d


def main(seed=1):
    os.makedirs(OUT, exist_ok=True)
    idx = json.load(open(os.path.join(SRC, "index.json"), encoding="utf-8"))
    for s in idx["scenarios"]:
        d = transform(s["id"], seed)
        with open(os.path.join(OUT, s["file"]), "w", encoding="utf-8") as fh:
            json.dump(d, fh, separators=(",", ":"))
    idx["standin"] = False
    idx["seed"] = seed
    with open(os.path.join(OUT, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(idx, fh, indent=2)
    print("wrote corrected fixtures, seed", seed)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
