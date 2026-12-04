"""Pick an adapter per port by configuration: config/adapters.yaml, overridable with ADAPTER_<PORT> env vars."""
import os
from pathlib import Path

import yaml

from app.adapters import fixture as fx
from app.adapters.reasoning import FaultReasoning, LLMReasoning, ResilientReasoning, RulesReasoning
from app.adapters.remediation import SimulatedCluster
from app.config import settings
from app.domain.ports import Ports

CONFIG = Path(__file__).resolve().parents[2] / "config" / "adapters.yaml"
DEFAULTS = {"metrics": "fixture", "logs": "fixture", "traces": "fixture", "changes": "fixture",
            "remediation": "simulated", "reasoning": "rules"}


def config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG.exists():
        cfg.update(yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {})
    for k in cfg:
        cfg[k] = os.environ.get(f"ADAPTER_{k.upper()}", cfg[k])
    return cfg


_SHARED_CLUSTER = SimulatedCluster()


def build_ports(scenario: str, cfg: dict | None = None) -> tuple[Ports, dict]:
    cfg = cfg or config()
    fd = fx.FixtureData(fx.load(scenario))
    live = None
    if "live" in (cfg["metrics"], cfg["logs"], cfg["traces"]):
        from app.adapters import live as live_mod
        live = live_mod
    pick = lambda port, fixture_cls, live_cls: (live_cls() if cfg[port] == "live" else fixture_cls(fd))
    ports = Ports(
        metrics=pick("metrics", fx.FixtureMetrics, getattr(live, "PrometheusMetrics", None)),
        logs=pick("logs", fx.FixtureLogs, getattr(live, "LokiLogs", None)),
        traces=pick("traces", fx.FixtureTraces, getattr(live, "TempoTraces", None)),
        changes=fx.FixtureChanges(fd), remediation=_SHARED_CLUSTER, clock=fx.SystemClock())
    return ports, {"default_reasoning": fd.d.get("reasoning_default"), "fixture": fd}


_LLM = {"breaker": None}


def llm_breaker_state() -> str:
    b = _LLM["breaker"]
    return b.breaker.state if b else "closed (no LLM call made yet)" if config()["reasoning"] == "llm" else "n/a (reasoning=%s)" % config()["reasoning"]


def build_reasoning(name: str, clock):
    if name == "rules":
        return RulesReasoning()
    if name == "fault":
        return FaultReasoning()
    if name == "llm":
        if _LLM["breaker"] is None:   # one shared breaker per process, so an outage is remembered across runs
            _LLM["breaker"] = ResilientReasoning(LLMReasoning(settings.ANTHROPIC_API_KEY, settings.AI_MODEL), RulesReasoning(), clock)
        return _LLM["breaker"]
    raise KeyError(name)
