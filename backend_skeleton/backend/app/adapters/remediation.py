"""Remediation adapters. The simulated cluster changes nothing real, and says so in every result."""


class SimulatedCluster:
    adapter = "simulated-cluster"

    def __init__(self):
        self.applied: dict[str, dict] = {}

    def apply(self, action: dict, dry_run: bool, idempotency_key: str) -> dict:
        if idempotency_key in self.applied:
            return {**self.applied[idempotency_key], "replayed": True}
        out = {"simulated": True, "adapter": self.adapter, "dry_run": dry_run, "action": action["action"],
               "target": action["target"], "replayed": False,
               "result": "would apply" if dry_run else "applied (simulated; no real cluster was touched)"}
        if not dry_run:
            self.applied[idempotency_key] = out
        return out

    def undo(self, action: dict, idempotency_key: str) -> dict:
        self.applied.pop(idempotency_key, None)
        return {"simulated": True, "adapter": self.adapter, "undone": action["action"], "target": action["target"]}
