"""Safety gate as a Chain of Responsibility. Adding a guard means writing one class and registering it;
no existing guard changes. Blocks outrank asks: a self-heal conflict is reported even when a human also changed it.

Order (exact): human-recency, emergency, self-heal ownership, sync window, idempotency, blast radius,
autonomy level, approval.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

HUMAN_RECENCY_MIN = 30
EMERGENCY_PREFIX = "EMERGENCY"


@dataclass
class Refusal:
    guard: str
    reason: str
    blocking: bool = False       # blocking = escalate; otherwise = ask a human


@dataclass
class Ctx:
    rev: dict
    as_of: datetime
    selfheal_paths: list = field(default_factory=list)
    idempotent: bool = True
    reversible: bool = True
    blast_radius: list = field(default_factory=lambda: [1])
    autonomy: str = "L1"
    approved: bool = False
    stage: str = "plan"          # "plan" or "execute"
    syncing: bool = False


def is_human(author: str) -> bool:
    name = author.split("@")[0].lower()
    return "@" in author and "bot" not in name


class Guard:
    name = "guard"
    nxt: Optional["Guard"] = None

    def check(self, ctx: Ctx) -> Optional[Refusal]:
        raise NotImplementedError

    def then(self, nxt: "Guard") -> "Guard":
        self.nxt = nxt
        return nxt

    def run(self, ctx: Ctx, out: list) -> list:
        r = self.check(ctx)
        if r:
            out.append(r)
        return self.nxt.run(ctx, out) if self.nxt else out


class HumanRecency(Guard):
    name = "human_recency"

    def check(self, c):
        age = (c.as_of - datetime.fromisoformat(c.rev["committed_at"])).total_seconds() / 60
        if is_human(c.rev["author"]) and 0 <= age < HUMAN_RECENCY_MIN:
            return Refusal(self.name, f"{c.rev['author']} changed this {age:.0f} minutes ago "
                                      f"(commit {c.rev['commit_sha']}, limit {HUMAN_RECENCY_MIN} minutes)")


class Emergency(Guard):
    name = "emergency_pattern"

    def check(self, c):
        if c.rev.get("is_emergency") or str(c.rev.get("message", "")).upper().startswith(EMERGENCY_PREFIX):
            return Refusal(self.name, f"Commit {c.rev['commit_sha']} matches the emergency pattern: a human made it deliberately")


class SelfHealOwnership(Guard):
    name = "selfheal_conflict"

    def check(self, c):
        if c.rev["repository"] in c.selfheal_paths:
            return Refusal(self.name, f"A GitOps controller with self-heal owns {c.rev['repository']} and reverts out-of-band "
                                      "changes within 30 seconds; a direct rollback would be reverted", blocking=True)


class SyncWindow(Guard):
    name = "sync_window"

    def check(self, c):
        s, m = c.rev.get("synced_at"), c.rev.get("merged_at")
        pending = c.syncing or (s and datetime.fromisoformat(s) > c.as_of and m is not None)
        if pending:
            return Refusal(self.name, "a sync of this repository is still in flight; acting now would race it", blocking=True)


class Idempotency(Guard):
    name = "idempotency"

    def check(self, c):
        if not (c.idempotent and c.reversible):
            return Refusal(self.name, "the action is not idempotent and reversible")


class BlastRadius(Guard):
    name = "blast_radius"

    def check(self, c):
        if len(c.blast_radius) > 1:
            return Refusal(self.name, f"the action touches {len(c.blast_radius)} targets; one at a time")


class AutonomyLevel(Guard):
    name = "autonomy_level"

    def check(self, c):
        if c.autonomy == "L0":
            return Refusal(self.name, "autonomy L0 (observe only, or the kill switch is on): no unattended action")


class Approval(Guard):
    name = "approval"

    def check(self, c):
        if c.stage == "execute" and not c.approved:
            return Refusal(self.name, "no named human has approved this exact action")


ORDER = [HumanRecency, Emergency, SelfHealOwnership, SyncWindow, Idempotency, BlastRadius, AutonomyLevel, Approval]


def build_chain(extra: Optional[list] = None) -> Guard:
    guards = [g() for g in ORDER] + [g() for g in (extra or [])]
    for a, b in zip(guards, guards[1:]):
        a.then(b)
    return guards[0]


def evaluate(ctx: Ctx, extra: Optional[list] = None) -> dict:
    refusals = build_chain(extra).run(ctx, [])
    blocking = next((r for r in refusals if r.blocking), None)
    first = blocking or (refusals[0] if refusals else None)
    return {"needs_approval": bool(refusals), "blocked": bool(blocking),
            "guard": first.guard if first else "none",
            "reason": first.reason if first else "Idempotent and reversible, no recent human or emergency change",
            "all_refusals": [{"guard": r.guard, "reason": r.reason, "blocking": r.blocking} for r in refusals]}
