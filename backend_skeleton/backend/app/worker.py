"""Separate worker process: drains the outbox. Run:  python -m app.worker   (add --once to drain once)"""
import sys
import time

from app.adapters import outbox
from app.adapters.registry import _SHARED_CLUSTER
from app.core.store import db, ensure_seeded, now_iso


def handle(kind: str, payload: dict, key: str) -> None:
    if kind == "action_dispatch":       # idempotent by key: a redelivery cannot apply twice
        _SHARED_CLUSTER.apply({"action": payload["action"], "target": payload["target"]}, False, key)
    elif kind == "notification":
        pass                            # the notifier adapter would send here


def tick() -> dict:
    with db() as con:
        return outbox.drain(con, handle, now_iso())


if __name__ == "__main__":
    ensure_seeded()
    once = "--once" in sys.argv
    while True:
        r = tick()
        print("outbox", r, flush=True)
        if once:
            break
        time.sleep(1.0)
