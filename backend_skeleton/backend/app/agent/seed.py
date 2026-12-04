import json

from app.agent.changes import FIXTURES
from app.database import SessionLocal
from app.models.models import Incident


def seed_incidents() -> None:
    with open(FIXTURES / "index.json", encoding="utf-8") as fh:
        scenarios = json.load(fh)["scenarios"]
    db = SessionLocal()
    try:
        for s in scenarios:
            incident_id = f"INC-{s['id']}"
            if not db.get(Incident, incident_id):
                db.add(Incident(id=incident_id, summary=s["title"], status="DETECTED"))
        db.commit()
    finally:
        db.close()