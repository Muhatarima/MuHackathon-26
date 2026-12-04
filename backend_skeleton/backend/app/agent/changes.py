import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "db" / "standin-fixtures" / "fixtures"


def load_changes(scenario: str) -> list[dict]:
    path = FIXTURES / f"scenario-{scenario}.compact.json"
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["config_revisions"]


if __name__ == "__main__":
    for c in load_changes("A"):
        print(c["id"], c["object_name"], c["previous_value"], "->",
              c["current_value"], c["author"], c["committed_at"])