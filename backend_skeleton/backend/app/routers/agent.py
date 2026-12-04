from fastapi import APIRouter, Depends, HTTPException

from app.agent.notify import notify_owner
from app.agent.suspects import rank_suspects
from app.auth import get_current_user

router = APIRouter(prefix="/incidents", tags=["incidents"])

SCENARIOS = set("ABCDEFGH")


def _scenario(incident_id: str) -> str:
    letter = incident_id.upper().removeprefix("INC-")
    if letter not in SCENARIOS:
        raise HTTPException(status_code=404, detail="Unknown incident")
    return letter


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