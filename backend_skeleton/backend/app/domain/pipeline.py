"""Pipes and Filters: Collect, Observe, Correlate, Attribute, Decide, Remediate, Verify, Learn.

Each stage takes the previous stage's typed output and returns its own. Any stage can end the chain
with a recorded reason (for example, insufficient evidence at Attribute)."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from app.domain import slo
from app.domain.attribution import attribute, classify, failures
from app.domain.evidence import evidence_from
from app.domain.safety import Ctx, evaluate
from app.domain.verify import verify_recovery

STAGES = ["Collect", "Observe", "Correlate", "Attribute", "Decide", "Remediate", "Verify", "Learn"]


@dataclass
class Collected:
    raw: dict


@dataclass
class Observed:
    collected: Collected
    slis: dict


@dataclass
class Correlated:
    observed: Observed
    classified: dict


@dataclass
class Attributed:
    correlated: Correlated
    attribution: dict


@dataclass
class Decision:
    attributed: Attributed
    safety: Optional[dict]
    action: Optional[dict]


@dataclass
class Remediated:
    decision: Decision
    outcome: dict


@dataclass
class Verified:
    remediated: Remediated
    verification: Optional[dict]


@dataclass
class Result:
    stages: list = field(default_factory=list)
    stopped_at: Optional[str] = None
    stop_reason: Optional[str] = None
    output: object = None


class Stop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def collect(ports, _):
    return Collected({"metrics": ports.metrics.query(), "logs": ports.logs.query(), "spans": ports.traces.spans(),
                      "_changes_report": ports.changes.list_changes()})


def observe(ports, c: Collected):
    m = c.raw["metrics"]
    return Observed(c, {"availability": slo.availability_from_metrics(m, 0.999), "latency": slo.latency_slis(m)})


def correlate(ports, o: Observed):
    acc = [l for l in o.collected.raw["logs"] if l.get("kind") == "access"]
    return Correlated(o, classify(failures(acc)))


def attribute_stage(ports, c: Correlated):
    att = attribute(evidence_from(c.observed.collected.raw))
    if att["verdict"] == "insufficient_evidence":
        raise Stop("insufficient evidence: " + "; ".join(f"{m['source']} {m['kind']}" for m in att["missing_evidence"]) )
    return Attributed(c, att)


def decide(ports, a: Attributed, autonomy="L1"):
    p = a.attribution["primary"]
    if not p:
        return Decision(a, None, None)      # nothing to roll back: cause outside the mesh, a storm, a gray failure
    rep = a.correlated.observed.collected.raw["_changes_report"]
    rev = next(c for c in rep["changes"] if c["id"] == p["change_id"])
    ctl = rep.get("context", {}).get("controllers", [])
    window = rep["context"]["window"]
    safety = evaluate(Ctx(rev=rev, as_of=datetime.fromisoformat(window["end"]),
                          selfheal_paths=[c["path"] for c in ctl if c.get("self_heal")], autonomy=autonomy))
    action = {"action": "roll_back", "target": f"{p['object_kind']}/{p['object_name']}", "revision_id": p["change_id"]}
    return Decision(a, safety, action)


def remediate(ports, d: Decision):
    if not d.action:
        raise Stop("no config change to remediate")
    if d.safety["blocked"]:
        raise Stop(f"blocked by {d.safety['guard']}: {d.safety['reason']}")
    if d.safety["needs_approval"]:
        return Remediated(d, {"status": "awaiting_approval", "guard": d.safety["guard"], "reason": d.safety["reason"]})
    out = ports.remediation.apply(d.action, False, f"pipe-{d.action['revision_id']}")
    return Remediated(d, out)


def verify(ports, r: Remediated):
    post = r.decision.attributed.correlated.observed.collected.raw["_changes_report"]["context"].get("post_remediation")
    if r.outcome.get("status") == "awaiting_approval" or not post:
        return Verified(r, None)
    return Verified(r, verify_recovery(post["samples"], 0.999, cause_removed=True))


def learn(ports, v: Verified):
    att = v.remediated.decision.attributed.attribution
    return {"lesson": f"{att['verdict']}: {att['verdict_reason']}", "verification": v.verification,
            "note": "suggestion only; no rule is changed automatically"}


PIPE = [("Collect", collect), ("Observe", observe), ("Correlate", correlate), ("Attribute", attribute_stage),
        ("Decide", decide), ("Remediate", remediate), ("Verify", verify), ("Learn", learn)]


def run_pipeline(ports, publish=lambda kind, payload: None) -> Result:
    res, data = Result(), None
    for name, fn in PIPE:
        try:
            data = fn(ports, data)
        except Stop as s:
            res.stages.append({"stage": name, "ok": False, "summary": s.reason})
            res.stopped_at, res.stop_reason = name, s.reason
            publish("stage_stopped", {"stage": name, "reason": s.reason})
            return res
        res.stages.append({"stage": name, "ok": True})
        publish("stage_completed", {"stage": name})
    res.output = data
    return res
