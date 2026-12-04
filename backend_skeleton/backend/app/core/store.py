"""SQLite storage and seeding of the 8 baseline scenarios from the fixtures."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.agent.changes import ADVANCED, FIXTURES
from app.agent.indicator import load_config
from app.agent.owners import owner_of
from app.core.rbac import User

DB_PATH = os.environ.get("DB_PATH", "core.db")
ON_EDGE_PATH = {"gateway-edge", "payments-api", "ledger-service", "kyc-service", "fx-rates-service"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS services(id TEXT PRIMARY KEY, owner TEXT, on_edge_path INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS slo(service TEXT PRIMARY KEY, objective REAL, window_days INTEGER,
  exclusions TEXT, page_burn_rate REAL, page_windows TEXT);
CREATE TABLE IF NOT EXISTS revisions(id TEXT PRIMARY KEY, repository TEXT, path TEXT, object_kind TEXT,
  object_name TEXT, field TEXT, previous_value TEXT, current_value TEXT, commit_sha TEXT, author TEXT,
  committed_at TEXT, message TEXT, is_emergency INTEGER, merged_at TEXT, synced_at TEXT);
CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY, scenario TEXT, summary TEXT, status TEXT,
  severity TEXT, severity_reason TEXT, attributed_cause TEXT, proposed_cause TEXT, analysis TEXT,
  facts TEXT, blast_radius TEXT, error_budget_consumed REAL, as_of TEXT,
  verified INTEGER DEFAULT 0, failed_verifications INTEGER DEFAULT 0, closure TEXT,
  closure_history TEXT DEFAULT '[]', verification TEXT);
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, incident_id TEXT, actions TEXT, approval_state TEXT);
CREATE TABLE IF NOT EXISTS actions(idempotency_key TEXT PRIMARY KEY, incident_id TEXT, outcome TEXT);
CREATE TABLE IF NOT EXISTS cluster(incident_id TEXT, object_name TEXT, field TEXT, value TEXT,
  PRIMARY KEY(incident_id, object_name, field));
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT, entity_id TEXT, event_type TEXT,
  actor TEXT, role TEXT, timestamp TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS agent_events(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, run_id INTEGER,
  seq INTEGER, ts TEXT, event TEXT);
CREATE TABLE IF NOT EXISTS agent_settings(id INTEGER PRIMARY KEY CHECK (id=1), level TEXT DEFAULT 'L1', kill INTEGER DEFAULT 0,
  updated_by TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS agent_control(incident_id TEXT PRIMARY KEY, takeover INTEGER DEFAULT 0, by TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS ai_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, status TEXT,
  model TEXT, input TEXT, output TEXT, error TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS ai_corrections(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, run_id INTEGER,
  target TEXT, original TEXT, corrected TEXT, reason TEXT, actor TEXT, role TEXT, created_at TEXT);
"""

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("PRAGMA journal_mode=WAL")   # two API instances and the worker share this file
    try:
        yield con
        con.commit()
    finally:
        con.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(con, entity_id: str, event_type: str, who, note: str) -> None:
    actor, role = (who.name, who.role) if isinstance(who, User) else (who, "system")
    con.execute(
        "INSERT INTO history(entity_id,event_type,actor,role,timestamp,note) VALUES(?,?,?,?,?,?)",
        (entity_id, event_type, actor, role, now_iso(), note),
    )


def reset_db() -> None:
    Path(DB_PATH).unlink(missing_ok=True)
    seed()


def _migrate(con) -> None:
    """Older core.db files lack the newer columns."""
    rev_cols = {r["name"] for r in con.execute("PRAGMA table_info(revisions)")}
    for col in ("merged_at", "synced_at"):
        if col not in rev_cols:
            con.execute(f"ALTER TABLE revisions ADD COLUMN {col} TEXT")
    have = {r["name"] for r in con.execute("PRAGMA table_info(incidents)")}
    for col, ddl in (("closure_history", "TEXT DEFAULT '[]'"), ("verification", "TEXT")):
        if col not in have:
            con.execute(f"ALTER TABLE incidents ADD COLUMN {col} {ddl}")


def ensure_seeded() -> None:
    with db() as con:
        con.executescript(SCHEMA)
        _migrate(con)
        n = con.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    if n == 0:
        seed()


def seed() -> None:
    cfg = load_config()
    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))["scenarios"]
    owner_teams = {
        "payments-api": "TEAM-PAYMENTS", "ledger-service": "TEAM-LEDGER",
        "settlement-service": "TEAM-SETTLEMENT", "kyc-service": "TEAM-RISK",
        "notification-service": "TEAM-PLATFORM", "fx-rates-service": "TEAM-PLATFORM",
        "fx-rates-cache": "TEAM-PLATFORM", "gateway-edge": "TEAM-PLATFORM",
    }
    with db() as con:
        con.executescript(SCHEMA)
        for sid, team in owner_teams.items():
            con.execute("INSERT OR IGNORE INTO services VALUES(?,?,?,?)",
                        (sid, owner_of(sid) or team, int(sid in ON_EDGE_PATH), ""))
            if sid in ON_EDGE_PATH:
                con.execute(
                    "INSERT OR IGNORE INTO slo VALUES(?,?,?,?,?,?)",
                    (sid, cfg["objective"], cfg["window_days"], json.dumps(cfg["exclusions"]),
                     cfg["ladder"][0]["burn"], json.dumps([cfg["ladder"][0]["long"], cfg["ladder"][0]["short"]])),
                )
        adv_dir = Path(os.environ.get("ADVANCED_DIR", ADVANCED))
        if (adv_dir / "index.json").exists():
            index = index + [{**x, "kind": "advanced"} for x in
                             json.loads((adv_dir / "index.json").read_text(encoding="utf-8"))["scenarios"]]
        for s in index:
            scenario = s["id"]
            base = adv_dir if s.get("kind") == "advanced" else FIXTURES
            data = json.loads((base / s["file"]).read_text(encoding="utf-8"))
            incident_id = f"INC-{scenario}"
            for rev in data.get("config_revisions") or data.get("change_events", []):
                con.execute(
                    "INSERT OR IGNORE INTO revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rev["id"], rev["repository"], rev["path"], rev["object_kind"], rev["object_name"],
                     rev["field"], rev["previous_value"], rev["current_value"], rev["commit_sha"],
                     rev["author"], rev["committed_at"], rev["message"], int(rev["is_emergency"]),
                     rev.get("merged_at"), rev.get("synced_at")))
                con.execute("INSERT OR REPLACE INTO cluster VALUES(?,?,?,?)",
                            (incident_id, f"{rev['object_kind']}/{rev['object_name']}", rev["field"],
                             rev["current_value"]))
            for m in data["metric_series"]:
                if m["name"] == "kube_pod_status_ready" and m["labels"].get("ready") == "false":
                    con.execute("INSERT OR REPLACE INTO cluster VALUES(?,?,?,?)",
                                (incident_id, f"Pod/{m['labels']['pod']}", "status", "CrashLoopBackOff"))
            selfheal = [c["path"] for c in data.get("controllers", []) if c.get("self_heal")]
            con.execute(
                "INSERT INTO incidents(id,scenario,summary,status,blast_radius,error_budget_consumed,as_of,facts) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (incident_id, scenario, s["title"], "ATTRIBUTING", json.dumps([]), 0.0, data["window"]["end"],
                 json.dumps({"selfheal_paths": selfheal})))
            log(con, incident_id, "incident_detected", "platform",
                f"scenario {scenario} replayed from the fixture: {s['title']}")
