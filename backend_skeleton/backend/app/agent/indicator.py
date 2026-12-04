import json
from datetime import datetime
from pathlib import Path

from app.agent.changes import FIXTURES

CONFIG_PATH = Path(__file__).resolve().parent / "slo_config.json"

RULES = {
    "canary": lambda r: r["is_canary"],
    "mesh_rejected": lambda r: r["mesh_rejected"],
    "retry": lambda r: r["attempt_number"] > 1,
}


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def load_rows(scenario: str) -> list[dict]:
    path = FIXTURES / f"scenario-{scenario}.compact.json"
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    cols = data["request_observations"]["columns"]
    return [dict(zip(cols, row)) for row in data["request_observations"]["rows"]]


def indicator(rows, enabled, objective):
    removed = {name: 0 for name in enabled}
    counted = failed = 0
    for r in rows:
        hit = next((n for n in enabled if RULES[n](r)), None)
        if hit:
            removed[hit] += 1
            continue
        counted += 1
        if r["outcome"] == "error":
            failed += 1
    rate = failed / counted if counted else 0.0
    return {
        "counted": counted,
        "failed": failed,
        "error_rate": rate,
        "burn_rate": rate / (1 - objective),
        "removed": removed,
    }


def load_fixture(scenario: str) -> dict:
    with open(FIXTURES / f"scenario-{scenario}.compact.json", encoding="utf-8") as fh:
        return json.load(fh)


def window_info(scenario: str) -> dict:
    """Window and request rate come from the fixture, never from constants."""
    w = load_fixture(scenario)["window"]
    start, end = datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"])
    return {"start": w["start"], "end": w["end"], "rate_per_second": w["rate_per_second"],
            "seconds": int((end - start).total_seconds()), "end_dt": end}


def indicator_from_metrics(series: list[dict], enabled, objective) -> dict:
    """Second path: the same indicator from metric series, with no request rows.

    Edge-path series are the unlabelled payments-api counters, or the stable rollout when a canary
    exists (canary exclusion). 429s are mesh-rejected sheds (mesh_rejected exclusion). Retries are
    not in these counters: user-visible counters count one attempt per user request.
    """
    def pick(name, **want):
        out = [m for m in series if m["name"] == name and m["labels"].get("service") == "payments-api"
               and all(m["labels"].get(k) == v for k, v in want.items())]
        return out

    has_canary = any(m["labels"].get("rollout") == "canary" for m in series)
    if "canary" in enabled and has_canary:
        total_s, err_s = pick("http_requests_total", rollout="stable"), pick("http_requests_errors_total", rollout="stable")
        canary = {"requests": sum(m["value"] for m in pick("http_requests_total", rollout="canary")),
                  "failed": sum(m["value"] for m in pick("http_requests_errors_total", rollout="canary"))}
    else:
        plain = lambda ms: [m for m in ms if "rollout" not in m["labels"]]
        total_s, err_s = plain(pick("http_requests_total")), plain(pick("http_requests_errors_total"))
        canary = {"requests": 0, "failed": 0}
    total = sum(m["value"] for m in total_s)
    shed = sum(m["value"] for m in err_s if m["labels"].get("status") == "429")
    failed = sum(m["value"] for m in err_s if m["labels"].get("status") != "429")
    if "mesh_rejected" in enabled:
        total -= shed
    else:
        failed += shed
    rate = failed / total if total else 0.0
    return {"counted": total, "failed": failed, "error_rate": rate, "burn_rate": rate / (1 - objective),
            "shed": shed, "canary": canary}


def report(scenario: str) -> dict:
    cfg = load_config()
    objective = cfg["objective"]
    enabled = tuple(cfg["exclusions"])
    rows = load_rows(scenario)
    result = indicator(rows, enabled, objective)
    result["objective"] = objective
    result["without_each_rule"] = {
        name: round(
            indicator(rows, tuple(n for n in enabled if n != name), objective)["error_rate"], 4
        )
        for name in enabled
    }
    result["raw_error_rate"] = round(indicator(rows, (), objective)["error_rate"], 4)
    win = window_info(scenario)
    result["window"] = {k: win[k] for k in ("start", "end", "rate_per_second", "seconds")}
    m = indicator_from_metrics(load_fixture(scenario)["metric_series"], enabled, objective)
    result["from_metrics"] = {"counted": m["counted"], "failed": m["failed"],
                              "error_rate": round(m["error_rate"], 4), "burn_rate": round(m["burn_rate"], 1)}
    # Errata: report canary health and shed rate next to the headline number.
    canary_rows = [r for r in rows if r["is_canary"]]
    shed_rows = sum(1 for r in rows if r["mesh_rejected"])
    result["canary_health"] = {"requests": len(canary_rows),
                               "failed": sum(1 for r in canary_rows if r["outcome"] == "error")}
    result["shed_rate"] = round(shed_rows / len(rows), 4) if rows else 0.0
    result["paths_agree"] = abs(m["error_rate"] - result["error_rate"]) < 0.002
    return result


if __name__ == "__main__":
    for s in "ABCDEFGH":
        r = report(s)
        print(s, r["counted"], r["failed"], round(r["error_rate"] * 100, 2),
              round(r["burn_rate"], 1), r["removed"])