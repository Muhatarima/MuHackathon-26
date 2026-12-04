from datetime import datetime

from app.agent.changes import load_changes
from app.agent.indicator import window_info

EDGE_PATH = {"payments-api", "ledger-service", "kyc-service", "fx-rates-service"}


def rank_suspects(scenario: str) -> list[dict]:
    suspects = []
    incident_time = window_info(scenario)["end_dt"]  # from the fixture window, not a constant
    for c in load_changes(scenario):
        committed = datetime.fromisoformat(c["committed_at"])
        age_min = (incident_time - committed).total_seconds() / 60
        score, reasons = 0, []
        if c["object_name"] in EDGE_PATH:
            score += 50
            reasons.append("on the edge request path")
        else:
            reasons.append("NOT on the edge request path")
        if 0 <= age_min <= 60:
            score += 40
            reasons.append(f"changed {age_min:.0f} min before the incident")
        else:
            reasons.append(f"changed {age_min:.0f} min before, too long ago")
        suspects.append({"change": c, "score": score, "reasons": reasons})
    return sorted(suspects, key=lambda s: s["score"], reverse=True)


if __name__ == "__main__":
    for s in rank_suspects("A"):
        c = s["change"]
        print(s["score"], c["id"], c["object_name"], "|", "; ".join(s["reasons"]))