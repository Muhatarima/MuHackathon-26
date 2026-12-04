from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agent.indicator import report
from app.agent.ladder import evaluate
from app.agent.notify import notify_owner
from app.agent.suspects import rank_suspects
from app.auth import get_current_user
from app.database import get_db
from app.models.models import Incident

router = APIRouter(prefix="/incidents", tags=["incidents"])

SCENARIOS = set("ABCDEFGH")


def _scenario(incident_id: str) -> str:
    letter = incident_id.upper().removeprefix("INC-")
    if letter not in SCENARIOS:
        raise HTTPException(status_code=404, detail="Unknown incident")
    return letter


def _out(i: Incident) -> dict:
    return {
        "id": i.id,
        "summary": i.summary,
        "severity": i.severity,
        "status": i.status,
        "attributed_cause": i.attributed_cause,
        "created_at": i.created_at.isoformat() if i.created_at else None,
    }


@router.get("")
def list_incidents(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return [_out(i) for i in db.query(Incident).order_by(Incident.id).all()]


@router.get("/{incident_id}")
def get_incident(incident_id: str, db: Session = Depends(get_db),
                 user=Depends(get_current_user)):
    incident = db.get(Incident, incident_id.upper())
    if incident is None:
        raise HTTPException(status_code=404, detail="Unknown incident")
    return _out(incident)


@router.get("/{incident_id}/indicator")
def get_indicator(incident_id: str, user=Depends(get_current_user)):
    scenario = _scenario(incident_id)
    return {"indicator": report(scenario), "ladder": evaluate(scenario)}


@router.get("/{incident_id}/suspects")
def get_suspects(incident_id: str, user=Depends(get_current_user)):
    scenario = _scenario(incident_id)
    return [
        {
            "change_id": s["change"]["id"],
            "object": s["change"]["object_name"],
            "score": s["score"],
            "reasons": s["reasons"],
            "change": s["change"],
        }
        for s in rank_suspects(scenario)
    ]


@router.post("/{incident_id}/notifications")
def notify(incident_id: str, send: bool = False, user=Depends(get_current_user)):
    scenario = _scenario(incident_id)
    record = notify_owner(scenario, send=send)
    if record is None:
        return {"notified": False, "reason": "no strong suspect or unknown owner"}
    return {"notified": True, **record}