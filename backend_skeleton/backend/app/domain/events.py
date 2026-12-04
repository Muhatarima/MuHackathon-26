"""Observer / domain events. Stages publish; the UI feed, the audit store and the notifier subscribe.
A stage never calls the UI directly."""
from collections import defaultdict


class EventBus:
    def __init__(self):
        self.subs = defaultdict(list)

    def subscribe(self, kind: str, fn) -> None:
        self.subs[kind].append(fn)

    def publish(self, kind: str, payload: dict) -> None:
        for fn in self.subs[kind] + self.subs["*"]:
            fn(kind, payload)


def replay_trajectory(events: list[dict]) -> dict:
    """Event sourcing: the trajectory summary is rebuilt from the append-only events alone."""
    tools = [e["tool"] for e in events if e.get("tool") and e["tool"] != "final"]
    rejected = [g for e in events for g in e.get("guardrails", []) if g["decision"] == "rejected"]
    stops = [g for e in events for g in e.get("guardrails", []) if g["decision"] == "stop"]
    flagged = [g for e in events for g in e.get("guardrails", []) if g["decision"] == "flagged"]
    last = events[-1] if events else {}
    status = ("escalated" if stops and stops[-1]["name"] != "KILL_SWITCH" else
              "stopped_kill_switch" if stops else "completed")
    return {"steps": len(events), "tools": tools, "rejections": [g["name"] for g in rejected],
            "stops": [g["name"] for g in stops], "injection_flags": len(flagged), "status": status,
            "tokens": last.get("tokens", 0)}
