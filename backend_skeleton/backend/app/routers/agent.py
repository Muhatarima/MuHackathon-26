from fastapi import APIRouter, Depends, HTTPException

from app.agent.notify import notify_owner
from app.agent.suspects import rank_suspects
from app.auth import get_current_user

router = APIRouter(prefix="/agent", tags=["agent"])

SCENARIOS = set("ABCDEFGH")


def _check(scenario: str) -> str:
    scenario = scenario.upper()
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=404, detail="Unknown scenario")
    return scenario


@router.get("/{scenario}/suspects")
def get_suspects(scenario: str, user=Depends(get_current_user)):
    scenario = _check(scenario)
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


@router.post("/{scenario}/notify")
def notify(scenario: str, send: bool = False, user=Depends(get_current_user)):
    scenario = _check(scenario)
    record = notify_owner(scenario, send=send)
    if record is None:
        return {"notified": False, "reason": "no strong suspect or unknown owner"}
    return {"notified": True, **record}