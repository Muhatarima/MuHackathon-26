from app.agent.indicator import indicator, load_config, load_rows

FIXTURE_MINUTES = 5


def minutes(text: str) -> int:
    return int(text[:-1]) * {"m": 1, "h": 60, "d": 1440}[text[-1]]


def window_burn(res: dict, window_min: int, objective: float, assumption: str) -> float:
    if assumption == "sustained" or window_min <= FIXTURE_MINUTES:
        return res["burn_rate"]
    per_minute = res["counted"] / FIXTURE_MINUTES
    total = per_minute * window_min
    return (res["failed"] / total) / (1 - objective)


def evaluate(scenario: str) -> dict:
    cfg = load_config()
    objective = cfg["objective"]
    assumption = cfg.get("long_window_assumption", "sustained")
    res = indicator(load_rows(scenario), tuple(cfg["exclusions"]), objective)
    tiers = []
    for t in cfg["ladder"]:
        long_b = window_burn(res, minutes(t["long"]), objective, assumption)
        short_b = window_burn(res, minutes(t["short"]), objective, assumption)
        tiers.append({
            "tier": t["tier"],
            "long_burn": round(long_b, 1),
            "short_burn": round(short_b, 1),
            "threshold": t["burn"],
            "fires": long_b >= t["burn"] and short_b >= t["burn"],
        })
    page = any(t["fires"] and t["tier"] in cfg["page_tiers"] for t in tiers)
    return {"burn_rate": round(res["burn_rate"], 1), "assumption": assumption,
            "tiers": tiers, "page": page}


if __name__ == "__main__":
    for s in "ABCDEFGH":
        r = evaluate(s)
        fired = [t["tier"] for t in r["tiers"] if t["fires"]]
        print(s, "burn", r["burn_rate"], "tiers firing", fired, "PAGE" if r["page"] else "no page")