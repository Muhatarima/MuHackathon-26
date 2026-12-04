"""The bounded agent: observe, plan, act through a typed tool, reflect, inside limits enforced by code.

The agent never writes incident state. It returns proposals; the application layer applies a human's
decision. Every step is an event (the trajectory), so a run can be replayed and audited.
"""
import json
import time

from app.domain import guardrails as g
from app.domain.attribution import attribute

RULES_STEP_NOTE = "deterministic rules adapter"


def _evidence_ids(results: dict) -> set:
    ids = set()
    for rows in results.values():
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict) and "id" in r:
                ids.add(r["id"])
    return ids


def _context(level, results, history, sanitized):
    # keys starting with "_" are for deterministic adapters only; an LLM adapter must drop them
    return {"autonomy": level, "tools": sorted(g.ALL_TOOLS), "results": sanitized, "history": history[-6:],
            "_raw": results}


def run_agent(ports, reasoning, level: str, killed, budget: g.Budget, emit, executed_last_hour=0,
              incident: dict | None = None) -> dict:
    """killed(): bool is polled before every step (the kill switch drops the run to L0 within one step)."""
    t0 = time.monotonic()
    state = {"attribution_accepted": False, "budget": budget, "executed_last_hour": executed_last_hour}
    results: dict = {}
    seen: dict = {}
    history: list = []
    out = {"status": "completed", "attribution": None, "plan": None, "executed": None, "explanation": None,
           "escalation": None, "rejections": [], "injections": [], "reasoning": reasoning.name,
           "results": results}
    tool_calls = tokens = 0
    changes_report = None
    sanitized: dict = {}

    def stop(guard, detail, step, emit_it=True):
        out["status"], out["escalation"] = "escalated", {"guard": guard, "reason": detail}
        if not emit_it:
            return          # the step event already carries the stop decision
        emit({"step": step, "tool": None, "guardrails": [{"name": guard, "decision": "stop", "detail": detail}],
              "summary": "run stopped; escalating with the trajectory"})

    for step in range(1, budget.max_steps + 2):
        if killed():
            out["status"] = "stopped_kill_switch"
            emit({"step": step, "tool": None, "guardrails": [{"name": "KILL_SWITCH", "decision": "stop",
                                                              "detail": "kill switch pressed: all incidents at L0"}]})
            return out
        if step > budget.max_steps:
            stop("BUDGET", f"more than {budget.max_steps} steps", step)
            return out
        if time.monotonic() - t0 > budget.max_seconds:
            stop("BUDGET", f"more than {budget.max_seconds}s wall-clock", step)
            return out
        started = time.monotonic()
        ctx = _context(level, results, history, sanitized)
        raw = reasoning.next_step(ctx)
        tokens += max(1, len(raw if isinstance(raw, str) else json.dumps(raw, default=str)) // 4)
        ev = {"step": step, "input_digest": g.digest({k: v for k, v in ctx.items() if not k.startswith("_")}),
              "guardrails": [], "tokens": tokens}
        try:
            if tokens > budget.max_tokens:
                raise g.Stop("BUDGET", f"more than {budget.max_tokens} tokens")
            parsed = g.parse_step(raw)
            ev["summary"] = parsed.get("summary", "")
            if "final" in parsed:
                out["explanation"] = parsed["final"].get("explanation") or parsed["final"].get("summary")
                ev.update(tool="final", args_digest=g.digest(parsed["final"]),
                          duration_ms=round((time.monotonic() - started) * 1000))
                emit(ev)
                break
            tool, args = parsed["tool"], parsed["args"]
            ev.update(tool=tool, args=args, args_digest=g.digest(args))
            key = (tool, json.dumps(args, sort_keys=True, default=str))
            seen[key] = seen.get(key, 0) + 1
            if seen[key] >= budget.loop_threshold:
                raise g.Stop("LOOP", f"identical '{tool}' call repeated {seen[key]} times")
            g.check_tool(tool, args)
            if tool == "propose_attribution":
                g.check_evidence(args["cited_evidence"], _evidence_ids(results))
            g.check_policy(tool, args, level, state)
            if tool in g.READ_TOOLS | g.PROPOSE_TOOLS | g.WRITE_TOOLS:
                tool_calls += 1
                if tool_calls > budget.max_tool_calls:
                    raise g.Stop("BUDGET", f"more than {budget.max_tool_calls} tool calls")
            res = _execute(tool, args, ports, results, state, out, level)
            if tool == "list_changes":
                changes_report = results["_changes_report"]
            ev["guardrails"].append({"name": "ALL", "decision": "allowed", "detail": "output, tool, evidence, policy passed"})
            if tool in g.READ_TOOLS:   # INPUT guardrail: untrusted text is scanned; instructions in it are never followed
                found = g.scan_untrusted(_untrusted_items(tool, res))
                if found:
                    out["injections"].extend(found)
                    ev["guardrails"].append({"name": "INPUT", "decision": "flagged",
                                             "detail": f"possible prompt injection in {[f['id'] for f in found]}; treated as data"})
            ev["result_digest"] = g.digest(res)
            ev["result_summary"] = _brief(tool, res)
            history.append({"tool": tool, "ok": True, "summary": ev["result_summary"]})
            sanitized[tool] = _sanitise(res)
            if tool == "escalate":
                out["status"] = "escalated"
                out["escalation"] = {"guard": "AGENT", "reason": args["reason"]}
                ev["duration_ms"] = round((time.monotonic() - started) * 1000)
                emit(ev)
                break
        except g.Stop as s:
            ev["guardrails"].append({"name": s.guard, "decision": "stop", "detail": s.detail})
            ev["duration_ms"] = round((time.monotonic() - started) * 1000)
            emit(ev)
            stop(s.guard, s.detail, step, emit_it=False)
            out["budget_used"] = {"steps": step, "tool_calls": tool_calls, "tokens": tokens,
                                  "seconds": round(time.monotonic() - t0, 2), "limits": budget.as_dict()}
            return out
        except g.Rejection as r:
            ev["guardrails"].append({"name": r.guard, "decision": "rejected", "detail": r.detail})
            out["rejections"].append({"step": step, "guard": r.guard, "detail": r.detail})
            history.append({"tool": ev.get("tool"), "ok": False, "rejected_by": r.guard, "detail": r.detail})
        ev["duration_ms"] = round((time.monotonic() - started) * 1000)
        emit(ev)
    out["budget_used"] = {"steps": step, "tool_calls": tool_calls, "tokens": tokens,
                          "seconds": round(time.monotonic() - t0, 2), "limits": budget.as_dict()}
    return out


def _untrusted_items(tool, res):
    if tool == "list_changes":
        return [{"id": c["id"], "field": "commit_message", "text": c.get("message", "")} for c in res["changes"]]
    if tool == "query_logs":
        return [{"id": r["id"], "field": "log", "text": r.get("text") or r.get("message", "")} for r in res]
    if tool == "get_trace":
        return [{"id": s["id"], "field": f"span_attr:{k}", "text": v} for s in res for k, v in s.get("attributes", {}).items()]
    return []


def _brief(tool, res):
    if isinstance(res, list):
        return f"{len(res)} record(s)"
    if isinstance(res, dict):
        return ", ".join(f"{k}" for k in list(res)[:5])
    return str(res)[:80]


def _sanitise(res):
    """What the model is shown: untrusted strings are wrapped as data and injections redacted."""
    def walk(x):
        if isinstance(x, str):
            return g.quote_untrusted(x) if len(x) > 20 else x
        if isinstance(x, list):
            return [walk(i) for i in x[:60]]
        if isinstance(x, dict):
            return {k: (v if k in ("id", "status", "value", "name", "labels", "source", "count") else walk(v)) for k, v in x.items()}
        return x
    return walk(res)


def _execute(tool, args, ports, results, state, out, level):
    if tool == "query_metrics":
        r = ports.metrics.query(args.get("name"), args.get("labels"))
        results.setdefault("metrics", []).extend(r)
        return r
    if tool == "query_logs":
        r = ports.logs.query(args.get("service"), args.get("flag"), args.get("limit", 200))
        results.setdefault("logs", []).extend(r)
        return r
    if tool == "get_trace":
        r = ports.traces.spans(args.get("trace_id"), args.get("service"))
        results.setdefault("spans", []).extend(r)
        return r
    if tool == "list_changes":
        r = ports.changes.list_changes(args.get("source"))
        results["_changes_report"] = r
        results.setdefault("changes", []).extend(r["changes"])
        return {"sources": r["sources"], "changes": r["changes"]}
    if tool == "propose_attribution":
        out["attribution"] = {**args, "proposed_by": "agent", "status": "proposal"}
        state["attribution_accepted"] = args["verdict"] == "attributed"
        return {"status": "proposed"}
    if tool == "propose_plan":
        out["plan"] = {**args, "status": "proposal"}
        return {"status": "proposed"}
    if tool == "execute_action":
        r = ports.remediation.apply({"action": args["action"], "target": args["target"]}, args["dry_run"], args["idempotency_key"])
        if not args["dry_run"]:
            state["executed_last_hour"] += 1
            out["executed"] = r
        return r
    return {"status": "noted"}
