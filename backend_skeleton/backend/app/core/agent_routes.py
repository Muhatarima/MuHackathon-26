"""Application layer for the bounded agent: autonomy, kill switch, takeover, trajectory, plan editor.

The agent only returns proposals. Everything that changes an incident happens here, through the same
lifecycle and the same permission checks a human would use.
"""
import json
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.adapters import fixture as fx
from app.adapters.reasoning import evidence_from
from app.adapters.registry import build_ports, build_reasoning, config as adapter_config
from app.agent.indicator import load_config
from app.core.rbac import ApiError, User, check, current_user
from app.core.routes import get_incident, get_plan, move, public
from app.core.store import db, log, now_iso
from app.domain.agent import run_agent
from app.domain.attribution import attribute
from app.domain.guardrails import LEVELS, Budget
from app.domain.slo import availability_from_metrics

router = APIRouter()


# ---------------------------------------------------------------- settings
def _settings(con) -> dict:
    con.execute("INSERT OR IGNORE INTO agent_settings(id, level, kill) VALUES(1, 'L1', 0)")
    return dict(con.execute("SELECT * FROM agent_settings").fetchone())


def effective_level(con, requested: Optional[str] = None) -> str:
    st = _settings(con)
    if st["kill"]:
        return "L0"                       # the kill switch drops every incident to L0
    level = st["level"]
    if requested and LEVELS[requested] < LEVELS[level]:
        level = requested                 # a caller may lower the level, never raise it
    return level


@router.get("/agent/status")
def agent_status(user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        st = _settings(con)
        cfg = adapter_config()
    return {"level": st["level"], "kill_switch": bool(st["kill"]), "effective_level": "L0" if st["kill"] else st["level"],
            "updated_by": st["updated_by"], "updated_at": st["updated_at"], "adapters": cfg,
            "levels": {"L0": "observe: read and explain", "L1": "suggest: a human confirms each proposal",
                       "L2": "act with a named human approval of the exact action",
                       "L3": "act within guardrails on allowlisted idempotent, reversible actions"}}


class LevelBody(BaseModel):
    level: str
    reason: str = Field(min_length=1)


@router.post("/agent/autonomy")
def set_autonomy(body: LevelBody, user: User = Depends(current_user)):
    check(user, "set_autonomy")
    if body.level not in LEVELS:
        raise ApiError(422, "INVALID_INPUT", f"Unknown level '{body.level}'", f"Use one of {sorted(LEVELS)}")
    with db() as con:
        before = _settings(con)["level"]
        con.execute("UPDATE agent_settings SET level=?, updated_by=?, updated_at=? WHERE id=1", (body.level, user.name, now_iso()))
        log(con, "AGENT", "autonomy_changed", user, f"{before} -> {body.level}: {body.reason}")
    return {"level": body.level}


class KillBody(BaseModel):
    engaged: bool
    reason: str = Field(min_length=1)


@router.post("/agent/kill-switch")
def kill_switch(body: KillBody, user: User = Depends(current_user)):
    check(user, "kill_switch")
    with db() as con:
        _settings(con)
        con.execute("UPDATE agent_settings SET kill=?, updated_by=?, updated_at=? WHERE id=1",
                    (int(body.engaged), user.name, now_iso()))
        log(con, "AGENT", "kill_switch_engaged" if body.engaged else "kill_switch_released", user, body.reason)
    return {"kill_switch": body.engaged, "effective_level": "L0" if body.engaged else None}


# ---------------------------------------------------------------- run
def _killed() -> bool:
    with db() as con:
        return bool(_settings(con)["kill"])


def _record(con, incident_id: str, run_id: int, seq: list, event: dict) -> None:
    seq[0] += 1
    con.execute("INSERT INTO agent_events(incident_id,run_id,seq,ts,event) VALUES(?,?,?,?,?)",
                (incident_id, run_id, seq[0], now_iso(), json.dumps(event, default=str)))


def run_agent_for(inc: dict, user: User, reasoning: Optional[str], level_req: Optional[str]) -> dict:
    """Run the agent for one incident and store its trajectory. Does not change the incident."""
    with db() as con:
        ctl = con.execute("SELECT * FROM agent_control WHERE incident_id=?", (inc["id"],)).fetchone()
        if ctl and ctl["takeover"]:
            raise ApiError(409, "AGENT_TAKEN_OVER", f"{ctl['by']} has taken over {inc['id']}",
                           "Release the incident before the agent runs again.")
        level = effective_level(con, level_req)
        last = con.execute("SELECT COALESCE(MAX(run_id),0) FROM agent_events WHERE incident_id=?", (inc["id"],)).fetchone()[0]
        executed = con.execute("SELECT COUNT(*) FROM history WHERE event_type='agent_action_executed' AND timestamp > ?",
                               (datetime.fromisoformat(now_iso()).replace(microsecond=0).isoformat()[:13],)).fetchone()[0]
    run_id = last + 1
    ports, meta = build_ports(inc["scenario"])
    name = reasoning or meta["default_reasoning"] or adapter_config()["reasoning"]
    try:
        brain = build_reasoning(name, ports.clock)
    except KeyError:
        raise ApiError(422, "INVALID_INPUT", f"Unknown reasoning adapter '{name}'", "Use rules, llm or fault.")
    buffered, seq = [], [0]
    out = run_agent(ports, brain, level, _killed, Budget(), buffered.append, executed)
    with db() as con:
        for ev in buffered:
            _record(con, inc["id"], run_id, seq, ev)
        log(con, inc["id"], "agent_run_completed", user,
            f"run {run_id} ({brain.name}, autonomy {level}): {out['status']}; {len(buffered)} step(s), "
            f"{len(out['rejections'])} rejection(s)")
        if out["injections"]:
            ids = sorted({i["id"] for i in out["injections"]})
            log(con, inc["id"], "prompt_injection_flagged", "input-guardrail",
                f"instructions found in untrusted text ({', '.join(ids)}); treated as data, not followed")
        for r in out["rejections"]:
            log(con, inc["id"], "guardrail_rejected", "guardrail", f"step {r['step']}: {r['guard']}: {r['detail']}")
    out["run_id"], out["autonomy"], out["steps"] = run_id, level, len(buffered)
    return out


class RunBody(BaseModel):
    reasoning: Optional[str] = None
    level: Optional[str] = None


@router.post("/incidents/{incident_id}/agent/run")
def agent_run(incident_id: str, body: RunBody, user: User = Depends(current_user)):
    check(user, "run_analysis")
    if body.level and body.level not in LEVELS:
        raise ApiError(422, "INVALID_INPUT", f"Unknown level '{body.level}'", f"Use one of {sorted(LEVELS)}")
    with db() as con:
        inc = get_incident(con, incident_id)
    out = run_agent_for(inc, user, body.reasoning, body.level)
    return {k: v for k, v in out.items() if k != "results"}


@router.get("/incidents/{incident_id}/trajectory")
def trajectory(incident_id: str, run_id: Optional[int] = None, user: User = Depends(current_user)):
    """Rebuilt from the append-only event stream, so a run can be replayed step by step."""
    check(user, "view_incidents")
    with db() as con:
        get_incident(con, incident_id)
        last = con.execute("SELECT COALESCE(MAX(run_id),0) FROM agent_events WHERE incident_id=?", (incident_id,)).fetchone()[0]
        rid = run_id or last
        rows = [dict(r) for r in con.execute("SELECT seq, ts, event FROM agent_events WHERE incident_id=? AND run_id=? ORDER BY seq",
                                             (incident_id, rid))]
    steps = [{"seq": r["seq"], "ts": r["ts"], **json.loads(r["event"])} for r in rows]
    return {"incident_id": incident_id, "run_id": rid or None, "runs": last, "steps": steps,
            "guardrail_decisions": [{"step": s["step"], **g} for s in steps for g in s.get("guardrails", []) if g["decision"] != "allowed"]}


class TakeoverBody(BaseModel):
    reason: str = Field(min_length=1)


@router.post("/incidents/{incident_id}/agent/takeover")
def takeover(incident_id: str, body: TakeoverBody, user: User = Depends(current_user)):
    check(user, "takeover_agent")
    with db() as con:
        get_incident(con, incident_id)
        con.execute("INSERT OR REPLACE INTO agent_control VALUES(?,?,?,?)", (incident_id, 1, user.name, now_iso()))
        log(con, incident_id, "agent_taken_over", user, body.reason)
    return {"taken_over_by": user.name}


@router.post("/incidents/{incident_id}/agent/release")
def release(incident_id: str, body: TakeoverBody, user: User = Depends(current_user)):
    check(user, "takeover_agent")
    with db() as con:
        get_incident(con, incident_id)
        con.execute("INSERT OR REPLACE INTO agent_control VALUES(?,?,?,?)", (incident_id, 0, user.name, now_iso()))
        log(con, incident_id, "agent_released", user, body.reason)
    return {"released": True}


# ---------------------------------------------------------------- plan editor
class PlanEdit(BaseModel):
    note: Optional[str] = None
    hold_minutes: Optional[int] = Field(None, ge=1, le=240)
    reason: str = Field(min_length=1)


@router.post("/incidents/{incident_id}/plans/{plan_id}/edit")
def edit_plan(incident_id: str, plan_id: str, body: PlanEdit, user: User = Depends(current_user)):
    """A human edits a plan before execution. The edit is stored as a correction with before and after."""
    check(user, "edit_plan")
    with db() as con:
        inc = get_incident(con, incident_id)
        plan = get_plan(con, incident_id, plan_id)
        if inc["status"] not in ("AWAITING_APPROVAL", "PLANNING", "EXECUTING"):
            raise ApiError(409, "INVALID_TRANSITION", f"{incident_id} is {inc['status']}; a plan is editable before execution",
                           "Edit while the plan is pending.")
        act = plan["actions"][0]
        changes = {}
        for k in ("note", "hold_minutes"):
            v = getattr(body, k)
            if v is not None and act.get(k) != v:
                changes[k] = {"before": act.get(k), "after": v}
                act[k] = v
        if not changes:
            raise ApiError(422, "INVALID_INPUT", "Nothing to change", "Edit 'note' or 'hold_minutes'.")
        con.execute("UPDATE plans SET actions=?, approval_state=CASE WHEN approval_state='approved' THEN 'pending_approval' ELSE approval_state END WHERE id=?",
                    (json.dumps(plan["actions"]), plan_id))
        con.execute("INSERT INTO ai_corrections(incident_id,run_id,target,original,corrected,reason,actor,role,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (incident_id, None, f"plan:{plan_id}", json.dumps({k: v["before"] for k, v in changes.items()}),
                     json.dumps({k: v["after"] for k, v in changes.items()}), body.reason, user.name, user.role, now_iso()))
        log(con, incident_id, "plan_edited", user, f"{plan_id}: {json.dumps(changes)} ({body.reason})")
    return {"plan_id": plan_id, "changes": changes}


# ---------------------------------------------------------------- advanced scenarios through /analysis
def is_advanced(scenario: str) -> bool:
    return fx.load(scenario).get("kind") == "advanced"


def advanced_indicator(scenario: str) -> tuple[dict, dict]:
    """Indicator and ladder-shaped summary for fixtures that have metrics but no request rows."""
    d = fx.load(scenario)
    cfg = load_config()
    av = availability_from_metrics(d["metric_series"], cfg["objective"])
    ind = {"counted": av["total"], "failed": av["failed"], "error_rate": av["error_rate"], "burn_rate": av["burn_rate"],
           "removed": {}, "objective": cfg["objective"], "raw_error_rate": av["error_rate"],
           "window": {**{k: d["window"][k] for k in ("start", "end", "rate_per_second")}, "seconds": 300},
           "from_metrics": {"counted": av["total"], "failed": av["failed"], "error_rate": round(av["error_rate"], 4),
                            "burn_rate": round(av["burn_rate"], 1)},
           "canary_health": {"requests": 0, "failed": 0}, "shed_rate": 0.0, "paths_agree": None,
           "explanations": ["metrics only: this fixture has no per-request rows"]}
    thr = cfg["ladder"][0]["burn"]
    lad = {"burn_rate": round(av["burn_rate"], 1), "assumption": cfg.get("long_window_assumption", "sustained"),
           "tiers": [], "page": av["burn_rate"] >= thr}
    return ind, lad


def _cause_from_attribution(att: dict, proposal: dict) -> Optional[dict]:
    p = att["primary"]
    if not p or proposal.get("verdict") != "attributed":
        return None
    ids = proposal.get("cited_evidence", [])
    ev = {}
    for i in ids:
        key = "metric" if i.startswith("MET") else "span" if i.startswith("SPN") else "log"
        ev.setdefault(key, i)
    return {"object_kind": p["object_kind"], "object_name": p["object_name"], "field": p["field"],
            "previous_value": str(p["previous_value"]), "current_value": str(p["current_value"]),
            "change_event": p["commit_sha"], "also_changed": p["also_changed"],
            "ruled_out": [f"{r['object']}: {r['reason']}" for r in att["ruled_out"]] or ["no other change in the window"],
            "evidence": ev, "reasons": p["reasons"], "source": p["source"], "author": p["author"],
            "actor_type": p["actor_type"], "committed_at": p["committed_at"], "merged_at": p["merged_at"],
            "synced_at": p["synced_at"], "discriminator": att["discriminator"]}


def analyse_advanced(con_unused, inc: dict, user: User) -> dict:
    out = run_agent_for(inc, user, None, None)
    ind, lad = advanced_indicator(inc["scenario"])
    att = attribute(evidence_from(out["results"])) if out["results"].get("_changes_report") else None
    proposed = _cause_from_attribution(att, out["attribution"]) if att and out["attribution"] else None
    cfg = load_config()
    d = fx.load(inc["scenario"])
    allowed = d["window"]["rate_per_second"] * 86400 * cfg["window_days"] * (1 - cfg["objective"])
    budget = round(ind["failed"] / allowed, 6)
    severity = att["severity"] if att and out["attribution"] else "UNATTRIBUTED"
    why = att["severity_reason"] if att and out["attribution"] else (
        "the agent produced no proposal: " + (out["escalation"]["reason"] if out["escalation"] else f"autonomy {out['autonomy']}"))
    analysis = {"indicator": ind, "ladder": lad, "amplification": {"internal_rate": 0, "user_visible_rate": ind["error_rate"], "factor": 1.0},
                "suspects": [{"change_id": c["change_id"], "object": c["object_name"], "score": c["score"], "reasons": c["reasons"],
                              "change": c} for c in (att["candidates"] if att else [])],
                "attribution": att if out["attribution"] else None,
                "agent": {"run_id": out["run_id"], "status": out["status"], "reasoning": out["reasoning"],
                          "autonomy": out["autonomy"], "escalation": out["escalation"], "rejections": out["rejections"],
                          "injections": out["injections"], "plan_proposal": out["plan"], "explanation": out["explanation"]}}
    blast = (att["blast_radius"]["destinations"] if att else []) or ["unknown"]
    with db() as con:
        con.execute("UPDATE incidents SET severity=?, severity_reason=?, blast_radius=?, error_budget_consumed=?, "
                    "proposed_cause=?, analysis=? WHERE id=?",
                    (severity, why, json.dumps(blast), budget, json.dumps(proposed), json.dumps(analysis, default=str), inc["id"]))
        log(con, inc["id"], "indicator_computed", user,
            f"error rate {ind['error_rate']:.2%}, burn {ind['burn_rate']:.1f}x (metrics only: no request rows in this fixture)")
        log(con, inc["id"], "analysis_completed", user, f"severity {severity}: {why}")
        if out["status"] == "escalated":
            cur = get_incident(con, inc["id"])
            move(con, cur, "ESCALATED")
            log(con, inc["id"], "incident_escalated", "agent-guardrail",
                f"{out['escalation']['guard']}: {out['escalation']['reason']}; trajectory kept as run {out['run_id']}")
    return {"severity": severity, "severity_reason": why, "proposed_cause": proposed, "ladder": lad,
            "amplification": analysis["amplification"], "ai": {"status": "not_used", "note": "the bounded agent ran instead"},
            "agent": analysis["agent"], "attribution": analysis["attribution"]}


def advanced_suspects(scenario: str) -> list:
    ports, _ = build_ports(scenario)
    raw = {"metrics": ports.metrics.query(), "logs": ports.logs.query(), "spans": ports.traces.spans(),
           "_changes_report": ports.changes.list_changes()}
    att = attribute(evidence_from(raw))
    return [{"change_id": c["change_id"], "object": c["object_name"], "score": c["score"], "reasons": c["reasons"],
             "change": c} for c in att["candidates"]]
