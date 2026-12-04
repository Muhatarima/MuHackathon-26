"""Fixture adapters: all driven ports on top of a fixture dict (baseline A-H or advanced I-R)."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from app.agent.changes import ADVANCED, FIXTURES
from app.domain.acl import normalise_service


def load(scenario: str) -> dict:
    """Find a scenario by letter: baseline set first, then advanced (ADVANCED_DIR may point at a variant)."""
    adv = Path(os.environ.get("ADVANCED_DIR", ADVANCED))
    for path in (FIXTURES / f"scenario-{scenario}.compact.json", adv / f"scenario-{scenario}.json"):
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    raise KeyError(scenario)


def _is_bot(author: str) -> bool:
    return "@" not in author or "bot" in author.split("@")[0].lower()


class FixtureData:
    """One shape for the rest of the app, whichever fixture family it came from."""
    def __init__(self, data: dict):
        self.d = data
        self.kind = data.get("kind", "baseline")

    @property
    def changes(self) -> list[dict]:
        if "change_events" in self.d:
            return self.d["change_events"]
        out = []
        for r in self.d.get("config_revisions", []):
            out.append({**r, "source": "git", "actor_type": "bot" if _is_bot(r["author"]) else "human"})
        return out

    @property
    def sources(self) -> dict:
        base = self.d.get("sources") or {s: {"available": True, "note": "no events in this fixture"}
                                         for s in ("git", "gitops", "k8s_audit", "feature_flags")}
        counts = {}
        for c in self.changes:
            counts[c["source"]] = counts.get(c["source"], 0) + 1
        return {k: {**v, "count": counts.get(k, 0)} for k, v in base.items()}

    @property
    def context(self) -> dict:
        d = self.d
        return {"window": d["window"], "gaps": d.get("gaps", []), "graph": d.get("service_graph"),
                "alerting": d.get("alerting_services", []), "controllers": d.get("controllers", []),
                "post_remediation": d.get("post_remediation")}


class FixtureMetrics:
    def __init__(self, fd): self.fd = fd

    def query(self, name=None, labels=None):
        out = []
        for m in self.fd.d["metric_series"]:
            if name and m["name"] != name:
                continue
            if labels and any(normalise_service(str(m["labels"].get(k, ""))) != normalise_service(str(v)) for k, v in labels.items()):
                continue
            out.append(m)
        return out


class FixtureLogs:
    def __init__(self, fd): self.fd = fd

    def query(self, service=None, flag=None, limit=200):
        out = [{**a, "kind": "access"} for a in self.fd.d.get("access_logs", [])]
        out += [{**l, "kind": "app"} for l in self.fd.d.get("log_lines", [])]
        if service:
            s = normalise_service(service)
            out = [r for r in out if s in normalise_service(r.get("service", "")) or f"reporter={s}" in r.get("text", "")
                   or f"dst={s}" in r.get("text", "")]
        if flag:
            out = [r for r in out if f" {flag} " in r.get("text", "")]
        return out[:limit]


class FixtureTraces:
    def __init__(self, fd): self.fd = fd

    def spans(self, trace_id=None, service=None):
        return [s for s in self.fd.d.get("trace_spans", [])
                if (not trace_id or s["trace_id"] == trace_id) and (not service or normalise_service(s["service"]) == normalise_service(service))]


class FixtureChanges:
    def __init__(self, fd): self.fd = fd

    def list_changes(self, source=None):
        ch = [c for c in self.fd.changes if not source or c["source"] == source]
        return {"sources": self.fd.sources, "changes": ch, "context": self.fd.context}


class SystemClock:
    def now(self): return datetime.now(timezone.utc)


class FixedClock:
    def __init__(self, at: datetime): self.at = at
    def now(self): return self.at
