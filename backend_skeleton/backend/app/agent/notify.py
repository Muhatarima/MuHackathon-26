import json
from datetime import datetime, timezone
from pathlib import Path

from app.agent.owners import owner_of
from app.agent.suspects import rank_suspects

OUTBOX = Path(__file__).resolve().parents[2] / "notifications.jsonl"


def build_message(suspect: dict) -> str:
    c = suspect["change"]
    return (
        f"Suspect change: {c['object_kind']}/{c['object_name']} "
        f"field {c['field']} went {c['previous_value']} -> {c['current_value']} "
        f"(commit {c['commit_sha']}, author {c['author']}, at {c['committed_at']}). "
        f"Why: {'; '.join(suspect['reasons'])}."
    )


def notify_owner(scenario: str):
    suspects = rank_suspects(scenario)
    if not suspects or suspects[0]["score"] < 50:
        return None
    top = suspects[0]
    owner = owner_of(top["change"]["object_name"])
    if owner is None:
        return None
    record = {
        "to": owner,
        "change_id": top["change"]["id"],
        "message": build_message(top),
        "status": "queued",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with open(OUTBOX, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    return record


if __name__ == "__main__":
    print(notify_owner("A"))