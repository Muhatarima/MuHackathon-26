import os
from pathlib import Path

from app.agent.suspects import rank_suspects


def _load_env() -> None:
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_env()


def owner_of(object_name: str):
    key = "OWNER_" + object_name.upper().replace("-", "_")
    return os.environ.get(key)


if __name__ == "__main__":
    top = rank_suspects("A")[0]
    name = top["change"]["object_name"]
    print("top suspect:", top["change"]["id"], name)
    print("owner:", owner_of(name))