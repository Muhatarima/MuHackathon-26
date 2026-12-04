"""SLO arithmetic. Pure functions; every exclusion explains itself."""
from dataclasses import dataclass
from typing import Callable


def burn_rate(error_rate: float, objective: float) -> float:
    return error_rate / (1 - objective) if objective < 1 else float("inf")


@dataclass(frozen=True)
class Exclusion:
    """Specification + Strategy: a named rule that removes requests from the indicator."""
    name: str
    matches: Callable[[dict], bool]
    reason: str          # human sentence, e.g. "rollout = canary"

    def explain(self, removed: int) -> str:
        return f"removed {removed:,} requests: {self.reason}"


EXCLUSIONS: dict[str, Exclusion] = {e.name: e for e in (
    Exclusion("canary", lambda r: bool(r["is_canary"]), "rollout = canary"),
    Exclusion("mesh_rejected", lambda r: bool(r["mesh_rejected"]), "mesh-rejected (rate limiter), not an application failure"),
    Exclusion("retry", lambda r: r["attempt_number"] > 1, "retried attempt, not a new user request"),
)}


def indicator(rows, enabled, objective) -> dict:
    specs = [EXCLUSIONS[n] for n in enabled]
    removed = {s.name: 0 for s in specs}
    counted = failed = 0
    for r in rows:
        hit = next((s for s in specs if s.matches(r)), None)
        if hit:
            removed[hit.name] += 1
            continue
        counted += 1
        failed += r["outcome"] == "error"
    rate = failed / counted if counted else 0.0
    return {"counted": counted, "failed": failed, "error_rate": rate, "burn_rate": burn_rate(rate, objective),
            "removed": removed, "explanations": [s.explain(removed[s.name]) for s in specs if removed[s.name]]}


def availability_from_metrics(series: list[dict], objective: float, service="gateway-edge") -> dict:
    tot = sum(m["value"] for m in series if m["name"] == "http_requests_total" and m["labels"].get("service") == service)
    err = sum(m["value"] for m in series if m["name"] == "http_requests_errors_total" and m["labels"].get("service") == service)
    rate = err / tot if tot else 0.0
    return {"service": service, "total": tot, "failed": err, "error_rate": rate, "burn_rate": burn_rate(rate, objective)}


def latency_slis(series: list[dict], objective: float = 0.99) -> list[dict]:
    """Fraction of requests under the latency threshold, per route. Fires when below the objective."""
    totals = {m["labels"]["route"]: m for m in series if m["name"] == "request_duration_total"}
    out = []
    for m in series:
        if m["name"] != "request_duration_le_500ms":
            continue
        route = m["labels"]["route"]
        total = totals[route]["value"]
        sli = m["value"] / total if total else 1.0
        out.append({"route": route, "service": m["labels"].get("service"), "sli": round(sli, 4),
                    "burn_rate": round(burn_rate(1 - sli, objective), 1), "firing": sli < objective})
    return out
