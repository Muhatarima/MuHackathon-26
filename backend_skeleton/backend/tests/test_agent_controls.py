"""Autonomy levels, kill switch, budgets, loop detection, adapter swap, breaker fallback."""
import json
import pytest
from datetime import datetime, timedelta, timezone
from app.adapters import fixture as fx
from app.adapters.reasoning import FaultReasoning, ResilientReasoning, RulesReasoning
from app.adapters.registry import build_ports, build_reasoning
from app.domain.agent import run_agent
from app.domain.guardrails import Budget
from app.domain.resilience import BreakerOpen, Bulkhead, CircuitBreaker, RetryBudget
from app.domain.lifecycle import InvalidTransition, State


def go(scenario="A", level="L1", reasoning=None, killed=lambda: False, budget=None, hourly=0):
    ports, meta = build_ports(scenario)
    ev = []
    out = run_agent(ports, reasoning or RulesReasoning(), level, killed, budget or Budget(), ev.append, hourly)
    return out, ev


def step(tool, args):
    return {"tool": tool, "args": args, "summary": "scripted"}


def test_L0_explains_but_never_proposes():
    out, _ = go(level="L0")
    assert out["attribution"] is None and out["plan"] is None and "L0 read-only" in out["explanation"]


def test_L1_proposes_attribution_and_plan_but_executes_nothing():
    out, _ = go(level="L1")
    assert out["attribution"]["verdict"] == "attributed" and out["plan"]["action"] == "roll_back" and out["executed"] is None


def test_execute_needs_L3_and_an_allowlisted_action():
    seq = [step("execute_action", {"action": "restart_pod", "target": "Pod/x", "idempotency_key": "k", "dry_run": False}),
           {"final": {"explanation": "done"}}]
    out, _ = go(level="L2", reasoning=FaultReasoning(seq))
    assert out["rejections"][0]["guard"] == "POLICY" and "L3" in out["rejections"][0]["detail"] and out["executed"] is None
    out, _ = go(level="L3", reasoning=FaultReasoning(seq))
    assert out["executed"]["simulated"] is True and out["executed"]["adapter"] == "simulated-cluster"


def test_git_rollback_is_never_agent_executable_even_at_L3():
    seq = [step("execute_action", {"action": "roll_back", "target": "DestinationRule/x", "idempotency_key": "k", "dry_run": False}),
           {"final": {"explanation": "x"}}]
    out, _ = go(level="L3", reasoning=FaultReasoning(seq))
    assert out["rejections"][0]["guard"] == "POLICY" and "human approval" in out["rejections"][0]["detail"] and out["executed"] is None


def test_hourly_action_limit_stops_execution():
    seq = [step("execute_action", {"action": "restart_pod", "target": "Pod/x", "idempotency_key": "k", "dry_run": False}),
           {"final": {"explanation": "x"}}]
    out, _ = go(level="L3", reasoning=FaultReasoning(seq), hourly=3)
    assert out["rejections"][0]["guard"] == "BUDGET" and out["executed"] is None


def test_kill_switch_drops_the_run_within_one_step():
    calls = {"n": 0}
    def killed():
        calls["n"] += 1
        return calls["n"] > 2          # pressed after two steps
    out, ev = go(killed=killed)
    assert out["status"] == "stopped_kill_switch" and len(ev) == 3 and ev[-1]["guardrails"][0]["name"] == "KILL_SWITCH"


def test_step_and_tool_budgets_escalate_with_trajectory():
    out, ev = go(budget=Budget(max_steps=2))
    assert out["status"] == "escalated" and out["escalation"]["guard"] == "BUDGET" and len(ev) >= 2
    out, _ = go(budget=Budget(max_tool_calls=2))
    assert out["escalation"]["guard"] == "BUDGET"
    out, _ = go(budget=Budget(max_tokens=10))
    assert out["escalation"]["guard"] == "BUDGET"


def test_args_validated_against_a_schema():
    out, _ = go(reasoning=FaultReasoning([step("query_logs", {"limit": "many"}), step("query_logs", {"bogus": 1}),
                                           {"final": {"explanation": "x"}}]))
    assert [r["guard"] for r in out["rejections"]] == ["TOOL_ARGS", "TOOL_ARGS"]


def test_every_step_is_recorded_with_digest_and_guardrail_decision():
    out, ev = go()
    assert ev and all("input_digest" in e and "guardrails" in e and "step" in e for e in ev)
    assert any(e.get("tool") == "list_changes" and e.get("result_digest") for e in ev)


def test_swap_adapter_by_configuration_only(monkeypatch):
    """Same incident, same domain code, a different reasoning adapter chosen by config alone."""
    ports, _ = build_ports("A")
    a = run_agent(ports, build_reasoning("rules", ports.clock), "L1", lambda: False, Budget(), lambda e: None)
    monkeypatch.setenv("ADAPTER_REASONING", "fault")
    from app.adapters import registry
    assert registry.config()["reasoning"] == "fault"
    b = run_agent(ports, build_reasoning(registry.config()["reasoning"], ports.clock), "L1", lambda: False, Budget(), lambda e: None)
    assert a["attribution"]["verdict"] == "attributed" and b["attribution"] is None and b["status"] == "escalated"


class Clk:
    def __init__(self): self.t = datetime(2026, 12, 3, tzinfo=timezone.utc)
    def now(self): return self.t


def test_llm_outage_opens_breaker_and_falls_back_to_rules():
    class Down:
        name = "llm"
        def next_step(self, ctx): raise RuntimeError("provider down")
    r = ResilientReasoning(Down(), RulesReasoning(), Clk())
    ports, _ = build_ports("A")
    out = run_agent(ports, r, "L1", lambda: False, Budget(), lambda e: None)
    assert out["attribution"]["verdict"] == "attributed" and r.breaker.state == "open" and r.fell_back >= 3


def test_breaker_recovers_after_reset_and_retry_budget_and_bulkhead():
    c = Clk(); b = CircuitBreaker(c, failures=1, reset_after_s=10)
    with pytest.raises(RuntimeError):
        b.call(lambda: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(BreakerOpen):
        b.call(lambda: 1)
    c.t += timedelta(seconds=11)
    assert b.call(lambda: 7) == 7 and b.state == "closed"
    rb = RetryBudget(ratio=0.2, floor=1)
    for _ in range(10): rb.note_call()
    assert [rb.allow_retry() for _ in range(4)] == [True, True, False, False]
    bh = Bulkhead(1); assert bh.enter() and not bh.enter(); bh.leave(); assert bh.enter()


def test_state_machine_makes_invalid_moves_impossible():
    s = State("DETECTED").to("ATTRIBUTING")
    with pytest.raises(InvalidTransition) as e:
        s.to("RESOLVED")
    assert e.value.allowed == ["ATTRIBUTED", "ESCALATED", "NEEDS_REVIEW"]
    with pytest.raises(AttributeError):
        s.name = "RESOLVED"
