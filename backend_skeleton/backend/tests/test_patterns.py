"""Design patterns: chain of responsibility, pipes and filters, saga, observer, outbox, replay."""
import os, sqlite3
from datetime import datetime
import pytest
from app.adapters import outbox
from app.adapters.registry import build_ports
from app.domain.events import EventBus, replay_trajectory
from app.domain.pipeline import STAGES, run_pipeline
from app.domain.safety import ORDER, Ctx, Guard, Refusal, evaluate
from app.domain.saga import Step, run_saga

AS_OF = datetime.fromisoformat("2026-12-03T02:10:00+06:00")


def rev(**kw):
    base = {"repository": "infra/mesh", "committed_at": "2026-12-03T00:00:00+06:00", "author": "release-bot@x.example",
            "commit_sha": "abc1234", "message": "tune", "is_emergency": False, "merged_at": None, "synced_at": None}
    return {**base, **kw}


def test_guard_order_is_exact():
    assert [g.name for g in (c() for c in ORDER)] == ["human_recency", "emergency_pattern", "selfheal_conflict", "sync_window",
                                                      "idempotency", "blast_radius", "autonomy_level", "approval"]


@pytest.mark.parametrize("kw,ctx,guard,blocked", [
    ({"author": "farhana@x.example", "committed_at": "2026-12-03T02:05:00+06:00"}, {}, "human_recency", False),
    ({"message": "EMERGENCY-123 stop the bleeding"}, {}, "emergency_pattern", False),
    ({}, {"selfheal_paths": ["infra/mesh"]}, "selfheal_conflict", True),
    ({"merged_at": "2026-12-03T02:09:00+06:00", "synced_at": "2026-12-03T02:12:00+06:00"}, {}, "sync_window", True),
    ({}, {"idempotent": False}, "idempotency", False),
    ({}, {"blast_radius": ["a", "b"]}, "blast_radius", False),
    ({}, {"autonomy": "L0"}, "autonomy_level", False),
    ({}, {"stage": "execute"}, "approval", False),
])
def test_each_guard_refuses_and_names_itself(kw, ctx, guard, blocked):
    r = evaluate(Ctx(rev=rev(**kw), as_of=AS_OF, **ctx))
    assert r["needs_approval"] and r["guard"] == guard and r["blocked"] is blocked and r["reason"]


def test_nothing_fires_for_a_safe_action_and_blocks_outrank_asks():
    assert evaluate(Ctx(rev=rev(), as_of=AS_OF))["guard"] == "none"
    r = evaluate(Ctx(rev=rev(author="f@x.example", committed_at="2026-12-03T02:08:00+06:00"), as_of=AS_OF, selfheal_paths=["infra/mesh"]))
    assert r["guard"] == "selfheal_conflict" and [x["guard"] for x in r["all_refusals"]] == ["human_recency", "selfheal_conflict"]


def test_adding_a_guard_changes_no_existing_guard():
    class Freeze(Guard):
        name = "change_freeze"
        def check(self, c): return Refusal(self.name, "change freeze is on")
    r = evaluate(Ctx(rev=rev(), as_of=AS_OF), extra=[Freeze])
    assert r["guard"] == "change_freeze" and len(ORDER) == 8


def test_pipeline_runs_all_eight_stages_and_publishes_events():
    ports, _ = build_ports("I")
    seen = []
    res = run_pipeline(ports, lambda k, p: seen.append((k, p["stage"])))
    assert [s["stage"] for s in res.stages] == STAGES and res.stopped_at is None
    assert [p for k, p in seen] == STAGES
    assert res.output["lesson"].startswith("attributed")


def test_a_stage_can_end_the_chain_with_a_recorded_reason():
    res = run_pipeline(build_ports("P")[0])
    assert res.stopped_at == "Attribute" and "insufficient evidence" in res.stop_reason and len(res.stages) == 4
    res = run_pipeline(build_ports("L")[0])
    assert res.stopped_at == "Remediate" and "no config change" in res.stop_reason


def test_pipeline_does_not_act_when_a_human_changed_it_minutes_ago():
    res = run_pipeline(build_ports("I")[0])
    assert res.output["verification"] is None      # waiting for a human: nothing remediated, nothing to verify


def test_saga_compensates_in_reverse_order_and_is_idempotent():
    log = []
    steps = [Step("revert_pr", lambda c: log.append("do1"), lambda c: log.append("undo1")),
             Step("ci", lambda c: log.append("do2"), lambda c: log.append("undo2")),
             Step("sync", lambda c: (_ for _ in ()).throw(RuntimeError("sync timed out")), lambda c: log.append("undo3"))]
    r = run_saga(steps, {})
    assert not r.ok and r.failed_at == "sync" and r.compensated == ["ci", "revert_pr"] and log == ["do1", "do2", "undo2", "undo1"]
    seen = set()
    ok = [Step("a", lambda c: 1)]
    assert run_saga(ok, {}, seen, "k").ok and run_saga(ok, {}, seen, "k").trace[0]["step"] == "idempotent_replay"
    pre = run_saga([Step("x", lambda c: 1, precondition=lambda c: False)], {})
    assert not pre.ok and "precondition" in pre.trace[0]["error"]


def test_observer_event_bus():
    bus, got = EventBus(), []
    bus.subscribe("stage_completed", lambda k, p: got.append(("audit", p["stage"])))
    bus.subscribe("*", lambda k, p: got.append(("ui", k)))
    bus.publish("stage_completed", {"stage": "Collect"})
    assert got == [("audit", "Collect"), ("ui", "stage_completed")]


def test_outbox_never_lost_never_duplicated_and_retried_after_a_crash(tmp_path):
    con = sqlite3.connect(tmp_path / "o.db"); con.row_factory = sqlite3.Row
    assert outbox.enqueue(con, "k1", "action_dispatch", {"a": 1}, "t") and not outbox.enqueue(con, "k1", "action_dispatch", {"a": 1}, "t")
    delivered = []
    def flaky(kind, payload, key):
        if not delivered and not getattr(flaky, "tried", False):
            flaky.tried = True
            raise RuntimeError("worker crashed")
        delivered.append(key)
    assert outbox.drain(con, flaky, "t") == {"sent": 0, "failed": 1}          # crash: still pending, not lost
    assert outbox.drain(con, flaky, "t") == {"sent": 1, "failed": 0}          # retried
    assert outbox.drain(con, flaky, "t") == {"sent": 0, "failed": 0} and delivered == ["k1"]   # exactly once


def test_replay_rebuilds_the_trajectory_from_events_alone():
    from app.domain.agent import run_agent
    from app.domain.guardrails import Budget
    from app.adapters.reasoning import FaultReasoning
    from app.adapters import fixture as fx
    import json
    steps = json.loads((fx.Path(__file__).resolve().parents[1] / "app/db/standin-fixtures/fixtures/agentic/llm-faults.json").read_text())["steps"]
    ports, _ = build_ports("A")
    ev = []
    out = run_agent(ports, FaultReasoning(steps), "L1", lambda: False, Budget(), ev.append)
    rp = replay_trajectory(ev)
    assert rp["status"] == out["status"] == "escalated" and rp["rejections"] == [r["guard"] for r in out["rejections"]]
    assert rp["stops"] == ["LOOP"] and rp["steps"] == len(ev)
