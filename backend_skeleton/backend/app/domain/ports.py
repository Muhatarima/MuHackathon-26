"""Ports. The domain depends on these Protocols only; adapters implement them.

Driven ports (the domain calls out): MetricsQuery, LogQuery, TraceQuery, ChangeEvent, Remediation,
Reasoning, Notification, AuditStore, Clock. Driving port (the world calls in): IncidentCommand.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional, Protocol


class MetricsQuery(Protocol):
    def query(self, name: Optional[str] = None, labels: Optional[dict] = None) -> list[dict]: ...


class LogQuery(Protocol):
    def query(self, service: Optional[str] = None, flag: Optional[str] = None,
              limit: int = 200) -> list[dict]: ...


class TraceQuery(Protocol):
    def spans(self, trace_id: Optional[str] = None, service: Optional[str] = None) -> list[dict]: ...


class ChangeEvent(Protocol):
    def list_changes(self, source: Optional[str] = None) -> dict:
        """{'sources': {name: {available, count, note}}, 'changes': [...]}. Every source is reported,
        including the ones that returned nothing."""


class Remediation(Protocol):
    def apply(self, action: dict, dry_run: bool, idempotency_key: str) -> dict: ...
    def undo(self, action: dict, idempotency_key: str) -> dict: ...


class Reasoning(Protocol):
    name: str

    def next_step(self, context: dict) -> Any:
        """Raw model output for the next agent step. May be malformed: the domain validates it."""


class Notification(Protocol):
    def send(self, message: dict) -> dict: ...


class AuditStore(Protocol):
    def append(self, stream: str, event: dict) -> None: ...
    def read(self, stream: str) -> list[dict]: ...


class Clock(Protocol):
    def now(self) -> datetime: ...


class IncidentCommand(Protocol):
    """What the API and UI call. Implemented by the application layer, not by a framework."""
    def analyse(self, incident_id: str, level: str) -> dict: ...


@dataclass
class Ports:
    metrics: MetricsQuery
    logs: LogQuery
    traces: TraceQuery
    changes: ChangeEvent
    remediation: Remediation
    clock: Clock
