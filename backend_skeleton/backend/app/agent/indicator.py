import json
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
    return result


if __name__ == "__main__":
    for s in "ABCDEFGH":
        r = report(s)
        print(s, r["counted"], r["failed"], round(r["error_rate"] * 100, 2),
              round(r["burn_rate"], 1), r["removed"])