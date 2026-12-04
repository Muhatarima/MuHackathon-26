import json
from pathlib import Path

import os

_BASE = Path(__file__).resolve().parent.parent / "db" / "standin-fixtures" / "fixtures"
# FIXTURE_SET picks the reading: "corrected" (errata, default for Part II checks) or "standin" (original).
FIXTURE_SET = os.environ.get("FIXTURE_SET", "corrected")
FIXTURES = _BASE / "corrected" if FIXTURE_SET == "corrected" else _BASE
ADVANCED = _BASE / "advanced"


def load_changes(scenario: str) -> list[dict]:
    path = FIXTURES / f"scenario-{scenario}.compact.json"
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["config_revisions"]


if __name__ == "__main__":
    for c in load_changes("A"):
        print(c["id"], c["object_name"], c["previous_value"], "->",
              c["current_value"], c["author"], c["committed_at"])