"""Collect stage: ingest the fixture's three signals the way the Collector would deliver them.

The real Collector (otel/collector.yaml) is not run here; this module models its delivery contract
so the platform's behaviour under a Collector outage can be shown and tested:
  * every record has a stable key (signal, record id, window start), so redelivery never double-counts;
  * during an outage nothing is stored and the platform reports a labelled DEGRADED mode;
  * on recovery the Collector's buffered batch is replayed; keys already stored are ignored.
"""
import json
import sqlite3

from app.agent.indicator import load_fixture

SCHEMA = """
CREATE TABLE IF NOT EXISTS ingested(signal TEXT, record_id TEXT, window_start TEXT, scenario TEXT,
  late INTEGER DEFAULT 0, PRIMARY KEY(signal, record_id, window_start, scenario));
CREATE TABLE IF NOT EXISTS collector_state(id INTEGER PRIMARY KEY CHECK (id=1), mode TEXT, since TEXT,
  outage_seconds INTEGER, buffered INTEGER);
"""


def init(con) -> None:
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO collector_state VALUES(1,'normal',NULL,0,0)")


def _records(scenario: str) -> list[tuple[str, str, str]]:
    d = load_fixture(scenario)
    ws = d["window"]["start"]
    return ([("metric", m["id"], ws) for m in d["metric_series"]]
            + [("log", x["id"], ws) for x in d["log_lines"]]
            + [("trace", x["id"], ws) for x in d["trace_spans"]])


def status(con) -> dict:
    init(con)
    st = dict(con.execute("SELECT * FROM collector_state").fetchone())
    counts = {r["signal"]: r["n"] for r in con.execute("SELECT signal, COUNT(*) n FROM ingested GROUP BY signal")}
    return {"mode": "degraded" if st["mode"] == "degraded" else "normal", "since": st["since"],
            "outage_seconds": st["outage_seconds"], "buffered_records": st["buffered"],
            "ingested": {"metric": counts.get("metric", 0), "log": counts.get("log", 0),
                         "trace": counts.get("trace", 0)},
            "note": ("DEGRADED: Collector unreachable. Live telemetry is not being stored; figures use the last "
                     "stored data and are labelled as such. Buffered batches will be replayed without double-counting.")
            if st["mode"] == "degraded" else "Collector delivering."}


def ingest(con, scenario: str) -> dict:
    """Deliver one scenario's records. In degraded mode they are buffered, not stored."""
    init(con)
    mode = con.execute("SELECT mode FROM collector_state").fetchone()["mode"]
    recs = _records(scenario)
    if mode == "degraded":
        con.execute("UPDATE collector_state SET buffered=buffered+?", (len(recs),))
        return {"stored": 0, "buffered": len(recs), "mode": "degraded"}
    stored = 0
    for sig, rid, ws in recs:
        try:
            con.execute("INSERT INTO ingested(signal,record_id,window_start,scenario) VALUES(?,?,?,?)",
                        (sig, rid, ws, scenario))
            stored += 1
        except sqlite3.IntegrityError:
            pass  # already counted
    return {"stored": stored, "duplicates_ignored": len(recs) - stored, "mode": "normal"}


def start_outage(con, seconds: int, now: str) -> dict:
    init(con)
    con.execute("UPDATE collector_state SET mode='degraded', since=?, outage_seconds=?, buffered=0", (now, seconds))
    return status(con)


def recover(con, scenarios: list[str]) -> dict:
    """Collector is back: replay what it buffered. Keys already stored are skipped."""
    init(con)
    buffered = con.execute("SELECT buffered FROM collector_state").fetchone()["buffered"]
    con.execute("UPDATE collector_state SET mode='normal', since=NULL, buffered=0")
    stored = dup = 0
    for sc in scenarios:
        for sig, rid, ws in _records(sc):
            try:
                con.execute("INSERT INTO ingested(signal,record_id,window_start,scenario,late) VALUES(?,?,?,?,1)",
                            (sig, rid, ws, sc))
                stored += 1
            except sqlite3.IntegrityError:
                dup += 1
    return {"replayed_late": stored, "duplicates_ignored": dup, "was_buffered": buffered, **status(con)}
