"""Verify: 'cause removed' and 'symptom resolved' are recorded separately, with a hold period."""


def verify_recovery(samples: list[dict], objective: float, cause_removed: bool, hold: int = 3) -> dict:
    budget = 1 - objective
    recent = samples[-hold:] if len(samples) >= hold else samples
    burns = [round(s["error_rate"] / budget, 1) for s in recent]
    resolved = len(recent) >= hold and all(b <= 1.0 for b in burns)
    attempts = [s.get("attempts_per_request", 1.0) for s in recent] or [1.0]
    storm = cause_removed and not resolved and (sum(attempts) / len(attempts)) > 1.5
    out = {"cause_removed": cause_removed, "symptom_resolved": resolved, "hold_minutes": hold,
           "burn_rates_in_hold": burns, "metastable": storm}
    if storm:
        out["recommended_step"] = {
            "action": "shed_load", "hold_minutes": 10, "repeat": False,
            "reason": "the cause is gone but retries sustain the overload; shed load once and hold, do not loop"}
    elif cause_removed and not resolved:
        out["recommended_step"] = {"action": "keep_watching", "hold_minutes": hold, "repeat": False,
                                   "reason": "cause removed; the hold period has not completed"}
    return out
