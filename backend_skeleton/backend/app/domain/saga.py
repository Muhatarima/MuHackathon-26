"""Command + Saga. A command has an idempotency key and a precondition; a saga runs steps in order and,
on failure, runs the compensations of the completed steps in reverse order."""
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class Step:
    name: str
    do: Callable[[dict], object]
    undo: Optional[Callable[[dict], object]] = None
    precondition: Optional[Callable[[dict], bool]] = None


@dataclass
class SagaResult:
    ok: bool
    trace: list = field(default_factory=list)
    failed_at: Optional[str] = None
    compensated: list = field(default_factory=list)


def run_saga(steps: list[Step], ctx: dict, seen_keys: Optional[set] = None, key: Optional[str] = None) -> SagaResult:
    seen_keys = seen_keys if seen_keys is not None else set()
    if key is not None and key in seen_keys:
        return SagaResult(True, [{"step": "idempotent_replay", "ok": True}])
    done, res = [], SagaResult(True)
    for st in steps:
        try:
            if st.precondition and not st.precondition(ctx):
                raise RuntimeError(f"precondition failed for {st.name}")
            out = st.do(ctx)
            res.trace.append({"step": st.name, "ok": True, "result": out})
            done.append(st)
        except Exception as exc:
            res.ok, res.failed_at = False, st.name
            res.trace.append({"step": st.name, "ok": False, "error": str(exc)})
            for prev in reversed(done):
                if prev.undo:
                    prev.undo(ctx)
                    res.compensated.append(prev.name)
            return res
    if key is not None:
        seen_keys.add(key)
    return res
