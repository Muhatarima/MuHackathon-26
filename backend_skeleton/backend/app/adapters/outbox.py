"""Transactional outbox. The message is written in the same transaction as the state change, so it is
never lost; a unique key means it is never duplicated; a separate worker drains it."""
import json
import sqlite3

SCHEMA = """CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, kind TEXT, payload TEXT,
  created_at TEXT, dispatched_at TEXT, attempts INTEGER DEFAULT 0, last_error TEXT)"""


def init(con) -> None:
    con.execute(SCHEMA)


def enqueue(con, key: str, kind: str, payload: dict, now: str) -> bool:
    """Call inside the caller's transaction. Returns False when the key already exists (no duplicate)."""
    init(con)
    try:
        con.execute("INSERT INTO outbox(key,kind,payload,created_at) VALUES(?,?,?,?)", (key, kind, json.dumps(payload), now))
        return True
    except sqlite3.IntegrityError:
        return False


def drain(con, handler, now: str, limit: int = 50) -> dict:
    """Deliver undispatched messages at-least-once to `handler`, mark each dispatched exactly once."""
    init(con)
    sent = failed = 0
    for row in con.execute("SELECT * FROM outbox WHERE dispatched_at IS NULL ORDER BY id LIMIT ?", (limit,)).fetchall():
        claimed = con.execute("UPDATE outbox SET attempts=attempts+1 WHERE id=? AND dispatched_at IS NULL", (row["id"],)).rowcount
        if not claimed:
            continue
        try:
            handler(row["kind"], json.loads(row["payload"]), row["key"])
        except Exception as exc:
            con.execute("UPDATE outbox SET last_error=? WHERE id=?", (str(exc), row["id"]))
            failed += 1
            continue
        con.execute("UPDATE outbox SET dispatched_at=? WHERE id=? AND dispatched_at IS NULL", (now, row["id"]))
        sent += 1
    return {"sent": sent, "failed": failed}
