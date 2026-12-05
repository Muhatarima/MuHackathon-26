"""The 13 statement endpoints plus agent extensions, on the real fixtures."""
import json
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.agent.indicator import report
from app.agent.notify import notify_owner
from app.agent.suspects import rank_suspects
from app.core import logic
from app.core.logic import SEVERITIES, TRANSITIONS, safety_check
from app.core.rbac import ApiError, User, check, current_user
from app.core.store import db, log, now_iso, reset_db
from app.agent.changes import FIXTURES
from app.agent.indicator import load_config
from app.domain.slo import EXCLUSIONS
from app.agent import ai_reasoner, collect
from app.config import settings

router = APIRouter()


# ------------------------------------------------------------ helpers
def get_incident(con, incident_id: str) -> dict:
    row = con.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"Incident '{incident_id}' was not found",
                       "Check the id. The platform never substitutes another record.")
    return dict(row)


def get_plan(con, incident_id: str, plan_id: str) -> dict:
    row = con.execute("SELECT * FROM plans WHERE id=? AND incident_id=?", (plan_id, incident_id)).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"Plan '{plan_id}' was not found on {incident_id}",
                       "List the incident to see its plans.")
    plan = dict(row)
    plan["actions"] = json.loads(plan["actions"])
    return plan


def move(con, inc: dict, new_status: str) -> None:
    allowed = TRANSITIONS.get(inc["status"], set())
    if new_status not in allowed:
        raise ApiError(409, "INVALID_TRANSITION",
                       f"Cannot move {inc['id']} from {inc['status']} to {new_status}",
                       f"Incident stays in {inc['status']}. Allowed next: {sorted(allowed)}")
    con.execute("UPDATE incidents SET status=? WHERE id=?", (new_status, inc["id"]))
    inc["status"] = new_status


def refuse(incident_id: str, who: User, status: int, code: str, message: str, detail: str):
    with db() as con:
        log(con, incident_id, "action_refused", who, f"{code}: {message}")
    raise ApiError(status, code, message, detail)


def public(inc: dict) -> dict:
    for k in ("attributed_cause", "proposed_cause", "analysis", "facts", "closure", "blast_radius",
              "closure_history", "verification"):
        if inc.get(k) and isinstance(inc[k], str):
            inc[k] = json.loads(inc[k])
    return inc


STAGES = ["Collect", "Observe", "Correlate", "Attribute", "Decide", "Remediate", "Verify", "Learn"]


def stages_for(inc: dict) -> list[dict]:
    """Where the incident is in the eight-stage workflow."""
    s, analysed = inc["status"], bool(inc.get("analysis"))
    done = {
        "Collect": True, "Observe": True,
        "Correlate": analysed,
        "Attribute": bool(inc.get("attributed_cause")),
        "Decide": s in ("AWAITING_APPROVAL", "EXECUTING", "VERIFYING", "RESOLVED", "ESCALATED"),
        "Remediate": s in ("VERIFYING", "RESOLVED"),
        "Verify": bool(inc.get("verified")),
        "Learn": s == "RESOLVED",
    }
    return [{"stage": n, "done": done[n]} for n in STAGES]


# ------------------------------------------------------------ read endpoints
@router.get("/services")
def services(user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM services")]


@router.get("/slo")
def slo(user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM slo")]
    for r in rows:
        r["exclusions"], r["page_windows"] = json.loads(r["exclusions"]), json.loads(r["page_windows"])
    return rows


@router.get("/observations")
def observations(scenario: str = "A", limit: int = Query(20, le=1000), user: User = Depends(current_user)):
    check(user, "view_incidents")
    from app.adapters import fixture as _fx
    try:
        data = _fx.load(scenario)
    except KeyError:
        raise ApiError(404, "NOT_FOUND", f"Fixture for scenario '{scenario}' not found", "Use A-R.")
    if "request_observations" not in data:
        return {"scenario": scenario, "total_requests": 0, "requests": [], "access_logs": data.get("access_logs", [])[:limit],
                "note": "this fixture has metrics and logs but no per-request rows"}
    block = data["request_observations"]
    cols, rows = block["columns"], block["rows"]
    named = [dict(zip(cols, r), id=f"REQ-{n:05d}") for n, r in enumerate(rows[:limit], start=1)]
    return {"scenario": scenario, "total_requests": len(rows), "requests": named}


@router.get("/incidents")
def list_incidents(severity: Optional[str] = None, status: Optional[str] = None,
                   service: Optional[str] = None, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM incidents ORDER BY id")]
    out = []
    for r in rows:
        if severity and r["severity"] != severity:
            continue
        if status and r["status"] != status:
            continue
        if service and service not in json.loads(r["blast_radius"] or "[]"):
            continue
        out.append({k: r[k] for k in ("id", "scenario", "summary", "status", "severity",
                                      "error_budget_consumed")})
    return out


@router.get("/incidents/{incident_id}")
def show_incident(incident_id: str, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        inc = get_incident(con, incident_id)
        plans = [dict(r) for r in con.execute("SELECT * FROM plans WHERE incident_id=?", (incident_id,))]
        hist = [dict(r) for r in con.execute("SELECT * FROM history WHERE entity_id=? ORDER BY id",
                                             (incident_id,))]
        cluster = [dict(r) for r in con.execute("SELECT object_name,field,value FROM cluster WHERE incident_id=?",
                                                (incident_id,))]
    for p in plans:
        p["actions"] = json.loads(p["actions"])
    inc = public(inc)
    # Error rate and burn rate are always present: from the stored analysis, else measured live.
    if inc.get("analysis"):
        ind, lad = inc["analysis"]["indicator"], inc["analysis"]["ladder"]
    else:
        from app.core import agent_routes
        if agent_routes.is_advanced(inc["scenario"]):
            ind, lad = agent_routes.advanced_indicator(inc["scenario"])
        else:
            ind, lad = report(inc["scenario"]), logic.evaluate(inc["scenario"])
    with db() as con:
        collector = collect.status(con)
    return {**inc, "error_rate": ind["error_rate"], "burn_rate": lad["burn_rate"],
            "indicator": ind, "ladder_assumption": lad.get("assumption"),
            "data_mode": collector["mode"], "stages": stages_for(inc),
            "plans": plans, "history": hist, "cluster": cluster}


@router.get("/revisions")
def revisions(path: Optional[str] = None, object_name: Optional[str] = None,
              user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM revisions ORDER BY committed_at DESC")]
    return [r for r in rows if (not path or r["path"] == path)
            and (not object_name or r["object_name"] == object_name)]


@router.get("/history/{entity_id}")
def history(entity_id: str, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM history WHERE entity_id=? ORDER BY id", (entity_id,))]


@router.get("/incidents/{incident_id}/indicator")
def indicator(incident_id: str, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        inc = get_incident(con, incident_id)
    from app.core import agent_routes
    if agent_routes.is_advanced(inc["scenario"]):
        ind, lad = agent_routes.advanced_indicator(inc["scenario"])
        return {"indicator": ind, "ladder": lad}
    return {"indicator": report(inc["scenario"]), "ladder": logic.evaluate(inc["scenario"])}


@router.get("/incidents/{incident_id}/suspects")
def suspects(incident_id: str, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        inc = get_incident(con, incident_id)
    from app.core import agent_routes
    if agent_routes.is_advanced(inc["scenario"]):
        return agent_routes.advanced_suspects(inc["scenario"])
    return [{"change_id": s["change"]["id"], "object": s["change"]["object_name"], "score": s["score"],
             "reasons": s["reasons"], "change": s["change"]} for s in rank_suspects(inc["scenario"])]


BASELINE_ERROR_RATE = 0.001   # synthetic 0.1% reference line, not measured data


@router.get("/incidents/{incident_id}/timeline")
def timeline(incident_id: str, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        inc = get_incident(con, incident_id)
    from app.adapters import fixture as fx
    from app.core import agent_routes
    d = fx.load(inc["scenario"])
    ro = d.get("request_observations")
    if not ro:
        ind = agent_routes.advanced_indicator(inc["scenario"])[0]
        return {"points": [], "change_at": None,
                "window_start": d["window"]["start"],
                "metric_total": {"counted": ind["counted"], "failed": ind["failed"],
                                 "error_rate": ind["error_rate"]}}
    specs = [EXCLUSIONS[n] for n in load_config()["exclusions"]]
    cols = ro["columns"]
    total, failed = {}, {}
    for row in ro["rows"]:
        r = dict(zip(cols, row))
        if any(s.matches(r) for s in specs):
            continue
        m = r["timestamp"] // 60
        total[m] = total.get(m, 0) + 1
        failed[m] = failed.get(m, 0) + (r["outcome"] == "error")
    if not total:
        return {"points": [], "change_at": None, "window_start": d["window"]["start"]}
    points = [{"minute_offset": m, "error_rate": round(failed[m] / total[m], 4)} for m in sorted(total)]
    first = min((m for m in total if failed[m]), default=min(total))
    baseline = [{"minute_offset": m, "error_rate": BASELINE_ERROR_RATE}
                for m in range(first - 60, first) if m not in total]
    sus = suspects(incident_id, user)
    synced = sus[0]["change"].get("synced_at") if sus else None
    change_at = first
    if synced:
        start = datetime.fromisoformat(d["window"]["start"])
        change_at = round((datetime.fromisoformat(synced) - start).total_seconds() / 60, 2)
    return {"points": baseline + points, "change_at": change_at, "window_start": d["window"]["start"]}


# ------------------------------------------------------------ agent: analysis + notification
@router.post("/incidents/{incident_id}/analysis")
def run_analysis(incident_id: str, user: User = Depends(current_user)):
    """The agent measures the SLO, ranks suspects and proposes a cause with evidence."""
    check(user, "run_analysis")
    with db() as con:
        inc = get_incident(con, incident_id)
        if inc["status"] != "ATTRIBUTING":
            raise ApiError(409, "INVALID_TRANSITION", f"{incident_id} is {inc['status']}, not ATTRIBUTING",
                           "Analysis runs while the incident is ATTRIBUTING.")
        from app.core import agent_routes
        if agent_routes.is_advanced(inc["scenario"]):
            return agent_routes.analyse_advanced(con, inc, user)
        res = logic.analyze(inc["scenario"])
        ai_state = _run_ai(con, inc, user, res)
        con.execute(
            "UPDATE incidents SET severity=?, severity_reason=?, blast_radius=?, error_budget_consumed=?, "
            "proposed_cause=?, analysis=?, summary=? WHERE id=?",
            (res["severity"], res["severity_reason"], json.dumps(res["blast_radius"]),
             res["error_budget_consumed"], json.dumps(res["proposed_cause"]),
             json.dumps({k: res[k] for k in ("indicator", "ladder", "amplification", "suspects")}),
             f"{inc['summary']}: error rate {res['indicator']['error_rate']:.1%}, "
             f"burn {res['ladder']['burn_rate']}x", incident_id))
        log(con, incident_id, "indicator_computed", user,
            f"error rate {res['indicator']['error_rate']:.2%}, burn {res['ladder']['burn_rate']}x "
            f"(rows and metric series {'agree' if res['indicator']['paths_agree'] else 'DISAGREE'}); "
            f"long window assumption: {res['ladder']['assumption']}")
        log(con, incident_id, "analysis_completed", user,
            f"severity {res['severity']}: {res['severity_reason']}")
        if ai_state["status"] == "needs_manual_review":
            move(con, inc, "NEEDS_REVIEW")
            log(con, incident_id, "cause_declined", "ai-reasoner",
                "The model could not interpret the evidence with enough support; input kept for manual review")
        return {"severity": res["severity"], "severity_reason": res["severity_reason"],
                "proposed_cause": res["proposed_cause"], "ladder": res["ladder"],
                "amplification": res["amplification"], "ai": ai_state}


# ------------------------------------------------------------ AI evidence analysis
def _store_ai_run(con, incident_id: str, status: str, payload, output, error) -> int:
    from app.core.store import now_iso
    cur = con.execute(
        "INSERT INTO ai_runs(incident_id,status,model,input,output,error,created_at) VALUES(?,?,?,?,?,?,?)",
        (incident_id, status, settings.AI_MODEL, json.dumps(payload), json.dumps(output) if output else None,
         error, now_iso()))
    return cur.lastrowid


def _ai_call(con, inc: dict, user: User):
    """Call the model and record the run either way. Returns (run_id, findings or None, error or None).
    The input is stored even on failure, so nothing the operator saw is lost."""
    try:
        payload, findings = ai_reasoner.run(inc["scenario"])
    except ai_reasoner.AIUnavailable as exc:
        payload = ai_reasoner.build_input(inc["scenario"])
        run_id = _store_ai_run(con, inc["id"], "unavailable", payload, None, str(exc))
        log(con, inc["id"], "ai_unavailable", user,
            f"run {run_id}: {exc}. Input preserved; rule-based analysis continues")
        return run_id, None, str(exc)
    status = "needs_manual_review" if findings["needs_manual_review"] else "ok"
    run_id = _store_ai_run(con, inc["id"], status, payload, findings, None)
    log(con, inc["id"], "ai_analysis_completed", user,
        f"run {run_id} ({settings.AI_MODEL}): {status}, {len(findings['change_assessments'])} change(s) read, "
        f"{len(findings['rejected_refs'])} citation(s) dropped")
    return run_id, findings, None


def _run_ai(con, inc: dict, user: User, res: dict) -> dict:
    """Inside /analysis: AI enriches the rule-based result; if it is down the workflow still completes."""
    run_id, findings, error = _ai_call(con, inc, user)
    if findings is None:
        return {"status": "unavailable", "run_id": run_id, "message": error,
                "note": "Showing rule-based analysis only. Input preserved; retry with POST /ai-analysis."}
    if findings["needs_manual_review"]:
        return {"status": "needs_manual_review", "run_id": run_id, "findings": findings,
                "note": "The model could not interpret the evidence with enough support; rule-based analysis shown."}
    logic.apply_ai(res, findings, inc["scenario"])
    return {"status": "ok", "run_id": run_id, "findings": findings}


@router.post("/incidents/{incident_id}/ai-analysis")
def ai_analysis_retry(incident_id: str, user: User = Depends(current_user)):
    """Run the model on its own (e.g. to retry after an outage). 503 if it is still unavailable."""
    check(user, "run_ai_analysis")
    with db() as con:
        inc = get_incident(con, incident_id)
        run_id, findings, error = _ai_call(con, inc, user)
    if findings is None:
        raise ApiError(503, "AI_UNAVAILABLE", "The AI service is unavailable",
                       f"Input preserved as run {run_id}. Rule-based analysis still works. Retry later. ({error})")
    return {"run_id": run_id, "status": "needs_manual_review" if findings["needs_manual_review"] else "ok",
            "findings": findings}


@router.post("/incidents/{incident_id}/narrative")
def narrative(incident_id: str, user: User = Depends(current_user)):
    """Causal narrative for the operator: what happened, what is still unknown, and the evidence IDs."""
    check(user, "run_ai_analysis")
    with db() as con:
        inc = get_incident(con, incident_id)
        run_id, findings, error = _ai_call(con, inc, user)
    if findings is None:
        raise ApiError(503, "AI_UNAVAILABLE", "The AI service is unavailable",
                       f"Input preserved as run {run_id}. Rule-based analysis still works. Retry later. ({error})")
    if findings["needs_manual_review"]:
        return {"status": "needs_manual_review", "run_id": run_id, "narrative": None,
                "unknowns": findings["unknowns"], "evidence": {},
                "note": "Not enough interpretable evidence for a narrative. Input kept; review manually."}
    origin = findings["trace_origin"]
    return {"status": "ok", "run_id": run_id, "model": settings.AI_MODEL, "narrative": findings["narrative"],
            "unknowns": findings["unknowns"],
            "evidence": {"logs": [f["log_id"] for f in findings["log_findings"]],
                         "changes": [a["change_id"] for a in findings["change_assessments"]],
                         "spans": [origin["span_id"]] if origin else []},
            "note": "Support labels are not probabilities."}


@router.get("/incidents/{incident_id}/ai-analysis")
def ai_analysis_latest(incident_id: str, user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        get_incident(con, incident_id)
        run = con.execute("SELECT * FROM ai_runs WHERE incident_id=? ORDER BY id DESC LIMIT 1",
                          (incident_id,)).fetchone()
        corr = [dict(r) for r in con.execute("SELECT * FROM ai_corrections WHERE incident_id=? ORDER BY id",
                                             (incident_id,))]
    if run is None:
        return {"status": "not_run", "run": None, "corrections": corr}
    r = dict(run)
    return {"status": r["status"], "run_id": r["id"], "model": r["model"], "error": r["error"],
            "created_at": r["created_at"], "input": json.loads(r["input"]),
            "findings": json.loads(r["output"]) if r["output"] else None, "corrections": corr}


class CorrectionBody(BaseModel):
    target: str = Field(min_length=1)       # e.g. "change_assessment:CFG-014" or "narrative"
    original: str = ""
    corrected: str = Field(min_length=1)
    reason: str = Field(min_length=1)


@router.post("/incidents/{incident_id}/ai-corrections")
def correct_ai(incident_id: str, body: CorrectionBody, user: User = Depends(current_user)):
    """The operator overrides an AI reading. The original stays; the correction is added beside it."""
    check(user, "correct_ai")
    from app.core.store import now_iso
    with db() as con:
        get_incident(con, incident_id)
        run = con.execute("SELECT id FROM ai_runs WHERE incident_id=? ORDER BY id DESC LIMIT 1",
                          (incident_id,)).fetchone()
        cur = con.execute(
            "INSERT INTO ai_corrections(incident_id,run_id,target,original,corrected,reason,actor,role,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (incident_id, run["id"] if run else None, body.target, body.original, body.corrected,
             body.reason, user.name, user.role, now_iso()))
        log(con, incident_id, "ai_correction_recorded", user,
            f"{body.target}: '{body.original}' -> '{body.corrected}' ({body.reason})")
        return {"correction_id": cur.lastrowid, "run_id": run["id"] if run else None}


@router.post("/incidents/{incident_id}/notifications")
def notify(incident_id: str, send: bool = False, user: User = Depends(current_user)):
    check(user, "notify_owner")
    with db() as con:
        inc = get_incident(con, incident_id)
        from app.core import agent_routes
        if agent_routes.is_advanced(inc["scenario"]):
            return {"notified": False, "reason": "owner notification is only wired for the baseline scenarios"}
        out = notify_owner(inc["scenario"], send=send)
        log(con, incident_id, "owner_notified" if out else "notify_skipped", user,
            json.dumps(out)[:300] if out else "no suspect scored high enough")
    return out or {"notified": False}


@router.post("/admin/reset")
def admin_reset(user: User = Depends(current_user)):
    check(user, "reset_demo")
    reset_db()
    return {"reset": True}


# ------------------------------------------------------------ write endpoints
class AttributionBody(BaseModel):
    object_kind: str = Field(min_length=1)
    object_name: str = Field(min_length=1)
    field: str = Field(min_length=1)
    previous_value: str
    current_value: str
    change_event: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    ruled_out: list[str] = []
    decline: bool = False
    reason: str = ""


def _attribute(con, inc, body: AttributionBody, user):
    if body.decline:
        move(con, inc, "NEEDS_REVIEW")
        log(con, inc["id"], "cause_declined", user, body.reason or "evidence insufficient")
        return {"status": inc["status"]}
    if body.change_event == "none":
        row = con.execute("SELECT * FROM cluster WHERE incident_id=? AND object_name=? AND field=?",
                          (inc["id"], f"{body.object_kind}/{body.object_name}", body.field)).fetchone()
        if row is None:
            raise ApiError(404, "NOT_FOUND", f"No {body.object_kind}/{body.object_name} in the cluster",
                           "The platform will not substitute a nearby object.")
    else:
        rev = con.execute("SELECT * FROM revisions WHERE commit_sha=? AND object_name=? AND field=?",
                          (body.change_event, body.object_name, body.field)).fetchone()
        if rev is None:
            raise ApiError(404, "NOT_FOUND",
                           f"No revision {body.change_event} for {body.object_kind}/{body.object_name}",
                           "The platform will not substitute a nearby object. Decline and request review instead.")
        if (rev["previous_value"], rev["current_value"]) != (body.previous_value, body.current_value):
            raise ApiError(422, "VALUE_MISMATCH", "Values do not match the stored revision",
                           f"Revision says {rev['previous_value']} -> {rev['current_value']}")
    if not body.ruled_out:
        raise ApiError(422, "INVALID_INPUT", "At least one ruled-out alternative is required",
                       "Name what you ruled out, or decline and request review.")
    move(con, inc, "ATTRIBUTED")
    cause = body.model_dump(exclude={"decline", "reason"})
    con.execute("UPDATE incidents SET attributed_cause=? WHERE id=?", (json.dumps(cause), inc["id"]))
    log(con, inc["id"], "cause_attributed", user,
        f"{body.object_kind}/{body.object_name} {body.field}: {body.previous_value} -> "
        f"{body.current_value} (commit {body.change_event}); ruled out {len(body.ruled_out)}")
    return {"status": inc["status"], "cause": cause}


@router.post("/incidents/{incident_id}/attribution")
def attribute(incident_id: str, body: AttributionBody, user: User = Depends(current_user)):
    check(user, "confirm_attribution")
    with db() as con:
        inc = get_incident(con, incident_id)
        return _attribute(con, inc, body, user)


@router.post("/incidents/{incident_id}/attribution/accept")
def accept_attribution(incident_id: str, user: User = Depends(current_user)):
    """One click: confirm the agent's proposed cause (or send to review if it found none)."""
    check(user, "confirm_attribution")
    with db() as con:
        inc = get_incident(con, incident_id)
        p = json.loads(inc["proposed_cause"]) if inc["proposed_cause"] else None
        if p is None:
            body = AttributionBody(object_kind="n/a", object_name="n/a", field="n/a", previous_value="",
                                   current_value="", change_event="n/a", actor=user.name, decline=True,
                                   reason="no suspect has enough evidence")
        else:
            body = AttributionBody(
                object_kind=p["object_kind"], object_name=p["object_name"], field=p["field"],
                previous_value=p["previous_value"], current_value=p["current_value"],
                change_event=p["change_event"], actor=user.name, ruled_out=p["ruled_out"])
        return _attribute(con, inc, body, user)


class PatchBody(BaseModel):
    severity: Optional[str] = None
    reason: str = ""
    status: Optional[Literal["NEEDS_REVIEW", "ATTRIBUTING"]] = None


@router.patch("/incidents/{incident_id}")
def patch_incident(incident_id: str, body: PatchBody, user: User = Depends(current_user)):
    check(user, "edit_incident")
    with db() as con:
        inc = get_incident(con, incident_id)
        if body.severity:
            if body.severity not in SEVERITIES:
                raise ApiError(422, "INVALID_INPUT", f"Unknown severity '{body.severity}'",
                               f"Use one of {sorted(SEVERITIES)}")
            if not body.reason:
                raise ApiError(422, "INVALID_INPUT", "A reason is required to change severity", "Add 'reason'.")
            con.execute("UPDATE incidents SET severity=?, severity_reason=? WHERE id=?",
                        (body.severity, body.reason, incident_id))
            log(con, incident_id, "severity_changed", user, f"{inc['severity']} -> {body.severity}: {body.reason}")
        if body.status:
            move(con, inc, body.status)
        return public(get_incident(con, incident_id))


class PlanBody(BaseModel):
    note: str = ""


@router.post("/incidents/{incident_id}/plans")
def create_plan(incident_id: str, body: PlanBody, user: User = Depends(current_user)):
    check(user, "create_plan")
    with db() as con:
        inc = get_incident(con, incident_id)
        if not inc["attributed_cause"]:
            raise ApiError(409, "INVALID_TRANSITION", "No attributed cause yet",
                           f"Incident is {inc['status']}. Attribute a cause first.")
        if inc["status"] == "ATTRIBUTED":
            move(con, inc, "PLANNING")
        elif inc["status"] != "PLANNING":
            raise ApiError(409, "INVALID_TRANSITION", f"Cannot plan from {inc['status']}",
                           "Plans are made from ATTRIBUTED or PLANNING.")
        cause = json.loads(inc["attributed_cause"])
        n = con.execute("SELECT COUNT(*) FROM plans").fetchone()[0] + 1
        plan_id, action_id = f"PLAN-{n:03d}", f"ACT-{n:03d}"
        if cause["change_event"] == "none":
            action = {"action_id": action_id, "action": "restart_pod",
                      "target": f"{cause['object_kind']}/{cause['object_name']}", "revision_id": None,
                      "ladder_level": "restart", "idempotency_class": "idempotent",
                      "reversibility": "reversible", "blast_radius": [cause["object_name"]],
                      "requires_approval": False, "blocked": False, "guard": "none",
                      "reason": "Restarting one crashed pod is idempotent and reversible", "approved": True}
        else:
            rev = dict(con.execute("SELECT * FROM revisions WHERE commit_sha=? AND object_name=? AND field=?",
                                   (cause["change_event"], cause["object_name"], cause["field"])).fetchone())
            facts = json.loads(inc["facts"] or "{}")
            from app.core import agent_routes
            g = safety_check(rev, datetime.fromisoformat(inc["as_of"]), facts.get("selfheal_paths", []),
                             agent_routes.effective_level(con))
            action = {"action_id": action_id, "action": "roll_back",
                      "target": f"{cause['object_kind']}/{cause['object_name']}", "revision_id": rev["id"],
                      "ladder_level": "roll_back", "idempotency_class": "idempotent",
                      "reversibility": "reversible", "blast_radius": [cause["object_name"]],
                      "requires_approval": g["needs_approval"], "blocked": g["blocked"],
                      "guard": g["guard"], "reason": g["reason"], "approved": not g["needs_approval"]}
        if action["blocked"]:
            state = "blocked"
        elif action["requires_approval"]:
            state = "pending_approval"
        else:
            state = "auto_allowed"
        con.execute("INSERT INTO plans VALUES(?,?,?,?)", (plan_id, incident_id, json.dumps([action]), state))
        log(con, incident_id, "plan_proposed", user, f"{plan_id}: {action['action']} {action['target']}")
        if action["blocked"]:
            log(con, incident_id, "incident_escalated", user, f"{plan_id}: {action['guard']}: {action['reason']}")
            move(con, inc, "ESCALATED")
        elif action["requires_approval"]:
            log(con, incident_id, "approval_requested", user, f"{plan_id}: {action['guard']}: {action['reason']}")
            move(con, inc, "AWAITING_APPROVAL")
        else:
            move(con, inc, "EXECUTING")
        return {"plan_id": plan_id, "actions": [action], "incident_status": inc["status"]}


class ApprovalBody(BaseModel):
    plan_id: str
    decision: Literal["approve", "reject", "escalate"]
    reason: str = ""


@router.post("/incidents/{incident_id}/approvals")
def approvals(incident_id: str, body: ApprovalBody, user: User = Depends(current_user)):
    with db() as con:
        get_incident(con, incident_id)
        get_plan(con, incident_id, body.plan_id)
    check(user, "approve_config_rollback" if body.decision == "approve" else "approve_plan")
    with db() as con:
        inc = get_incident(con, incident_id)
        plan = get_plan(con, incident_id, body.plan_id)
        if inc["status"] != "AWAITING_APPROVAL":
            raise ApiError(409, "INVALID_TRANSITION", f"{incident_id} is {inc['status']}, not awaiting approval",
                           "Approvals only apply while the incident is AWAITING_APPROVAL.")
        if body.decision == "approve":
            for a in plan["actions"]:
                a["approved"] = True
            con.execute("UPDATE plans SET actions=?, approval_state='approved' WHERE id=?",
                        (json.dumps(plan["actions"]), body.plan_id))
            move(con, inc, "EXECUTING")
            log(con, incident_id, "approval_granted", user, f"{body.plan_id} approved. {body.reason}")
        elif body.decision == "reject":
            con.execute("UPDATE plans SET approval_state='rejected' WHERE id=?", (body.plan_id,))
            move(con, inc, "NEEDS_REVIEW")
            log(con, incident_id, "action_refused", user, f"{body.plan_id} rejected. {body.reason}")
        else:
            move(con, inc, "ESCALATED")
            log(con, incident_id, "incident_escalated", user, f"{body.plan_id}: {body.reason}")
        return {"status": inc["status"], "decided_by": user.name, "role": user.role}


class ActionBody(BaseModel):
    plan_id: str
    action_id: str
    action: str
    target: str
    idempotency_key: str = Field(min_length=1)


@router.post("/incidents/{incident_id}/actions")
def execute_action(incident_id: str, body: ActionBody, user: User = Depends(current_user)):
    with db() as con:
        inc = get_incident(con, incident_id)
        plan = get_plan(con, incident_id, body.plan_id)
        act = next((a for a in plan["actions"] if a["action_id"] == body.action_id), None)
        if act is None or act["target"] != body.target or act["action"] != body.action:
            raise ApiError(404, "NOT_FOUND", f"Action '{body.action_id}' does not match plan {body.plan_id}",
                           "Check action_id, action and target.")
        prior = con.execute("SELECT outcome FROM actions WHERE idempotency_key=?",
                            (body.idempotency_key,)).fetchone()
        if prior:
            log(con, incident_id, "action_replayed", user, f"key {body.idempotency_key}: duplicate suppressed")
            return {**json.loads(prior["outcome"]), "replayed": True}

    check(user, "execute_action")
    if act["requires_approval"] and not act["approved"]:
        # Three different 409s so the caller can tell which guard fired.
        code = {"human_recency": "RECENT_HUMAN_CHANGE", "selfheal_conflict": "SELFHEAL_CONFLICT"}.get(
            act["guard"], "APPROVAL_REQUIRED")
        message = (act["reason"] if code != "APPROVAL_REQUIRED"
                   else f"This action requires approval that has not been granted ({act['reason']})")
        refuse(incident_id, user, 409, code, message,
               f"Incident left in {inc['status']}. Approval needed from role: platform_engineer. "
               "Propose it and wait; do not retry automatically.")

    with db() as con:
        inc = get_incident(con, incident_id)
        if inc["status"] != "EXECUTING":
            raise ApiError(409, "INVALID_TRANSITION", f"{incident_id} is {inc['status']}, not EXECUTING",
                           "Actions run only after the plan is approved (or auto-allowed).")
        if act["action"] == "restart_pod":
            key = (incident_id, act["target"], "status")
            after = "Running"
        else:
            rev = dict(con.execute("SELECT * FROM revisions WHERE id=?", (act["revision_id"],)).fetchone())
            key = (incident_id, rev["object_kind"] + "/" + rev["object_name"], rev["field"])
            after = rev["previous_value"]
        before = con.execute("SELECT value FROM cluster WHERE incident_id=? AND object_name=? AND field=?",
                             key).fetchone()["value"]
        con.execute("UPDATE cluster SET value=? WHERE incident_id=? AND object_name=? AND field=?",
                    (after, *key))
        if act["action"] != "restart_pod":   # the same commit may have changed more than one field
            for sib in con.execute("SELECT * FROM revisions WHERE commit_sha=? AND object_name=? AND id!=?",
                                   (rev["commit_sha"], rev["object_name"], rev["id"])).fetchall():
                con.execute("UPDATE cluster SET value=? WHERE incident_id=? AND object_name=? AND field=?",
                            (sib["previous_value"], incident_id, f"{sib['object_kind']}/{sib['object_name']}", sib["field"]))
        outcome = {"status": "executed", "action_id": body.action_id, "target": body.target,
                   "before": before, "after": after, "actor": user.name}
        con.execute("INSERT INTO actions VALUES(?,?,?)", (body.idempotency_key, incident_id, json.dumps(outcome)))
        log(con, incident_id, "action_executed", user, f"{body.target}: {before} -> {after}")
        # same transaction as the state change: never lost, never duplicated (unique key)
        from app.adapters import outbox
        outbox.enqueue(con, body.idempotency_key, "action_dispatch", {"incident": incident_id, "action": act["action"],
                       "target": body.target, "adapter": "simulated-cluster"}, now_iso())
        outbox.enqueue(con, f"notify-{body.idempotency_key}", "notification",
                       {"incident": incident_id, "text": f"{body.target} {before} -> {after}"}, now_iso())
        move(con, inc, "VERIFYING")
        return {**outcome, "replayed": False}


class VerificationBody(BaseModel):
    observed_error_rate: Optional[float] = None


@router.post("/incidents/{incident_id}/verification")
def verify(incident_id: str, body: VerificationBody, user: User = Depends(current_user)):
    check(user, "verify_recovery")
    with db() as con:
        inc = get_incident(con, incident_id)
        if inc["verified"] and inc["verification"]:
            log(con, incident_id, "action_replayed", user, "verification repeated: original result returned")
            return {**json.loads(inc["verification"]), "replayed": True}
        if inc["status"] != "VERIFYING":
            raise ApiError(409, "INVALID_TRANSITION", f"{incident_id} is {inc['status']}, not VERIFYING",
                           "Verify after an action has been executed.")
        from app.adapters import fixture as _fx
        post = _fx.load(inc["scenario"]).get("post_remediation") or {}
        if post.get("samples") and body.observed_error_rate is None:
            return _verify_with_hold(con, inc, user, post["samples"], incident_id)
        rate = logic.recovery_error_rate(inc["scenario"], body.observed_error_rate)
        burn = rate / (1 - load_config()["objective"])
        if burn <= 1.0:
            result = {"recovered": True, "error_rate": rate, "burn_rate": burn}
            con.execute("UPDATE incidents SET verified=1, verification=? WHERE id=?",
                        (json.dumps(result), incident_id))
            log(con, incident_id, "recovery_verified", user, f"error rate {rate:.3%}, burn {burn:.1f}x")
            return {**result, "replayed": False}
        fails = inc["failed_verifications"] + 1
        con.execute("UPDATE incidents SET failed_verifications=? WHERE id=?", (fails, incident_id))
        if fails >= 2:
            move(con, inc, "ESCALATED")
            log(con, incident_id, "incident_escalated", user, f"recovery failed twice, rate {rate:.3%}")
        else:
            move(con, inc, "PLANNING")
            log(con, incident_id, "verification_failed", user, f"rate {rate:.3%}, burn {burn:.1f}x; replanning")
        return {"recovered": False, "error_rate": rate, "burn_rate": burn, "status": inc["status"]}


def _verify_with_hold(con, inc, user, samples, incident_id):
    """R12: 'cause removed' and 'symptom resolved' are recorded separately, with a hold period.
    A metastable retry storm gets one held load-shedding step, never a loop."""
    from app.domain.verify import verify_recovery
    v = verify_recovery(samples, load_config()["objective"], cause_removed=True)
    log(con, incident_id, "cause_removed_recorded", user, "the change was rolled back (cause removed); symptom is checked separately")
    if v["symptom_resolved"]:
        con.execute("UPDATE incidents SET verified=1, verification=? WHERE id=?",
                    (json.dumps({"recovered": True, **v}), incident_id))
        log(con, incident_id, "recovery_verified", user, f"symptom resolved: burn {v['burn_rates_in_hold']} over the {v['hold_minutes']}-minute hold")
        return {"recovered": True, **v, "replayed": False}
    fails = inc["failed_verifications"] + 1
    con.execute("UPDATE incidents SET failed_verifications=? WHERE id=?", (fails, incident_id))
    step = v.get("recommended_step")
    log(con, incident_id, "verification_failed", user,
        f"cause removed, symptom persists (burn {v['burn_rates_in_hold']}); "
        + (f"metastable retry storm: propose ONE held {step['action']} step for {step['hold_minutes']} min, no repeat" if v["metastable"] else "keep watching"))
    if fails >= 2:
        move(con, inc, "ESCALATED")
        log(con, incident_id, "incident_escalated", user, "symptom still present after the held step; a human takes over")
    else:
        move(con, inc, "PLANNING")
    return {"recovered": False, **v, "status": inc["status"]}


class ClosureBody(BaseModel):
    recovery: str = "indicator recovered"


@router.post("/incidents/{incident_id}/closure")
def close(incident_id: str, body: ClosureBody, user: User = Depends(current_user)):
    check(user, "close_incident")
    with db() as con:
        inc = get_incident(con, incident_id)
    if not inc["verified"]:
        refuse(incident_id, user, 409, "VERIFICATION_REQUIRED",
               "A verification must be recorded before closure",
               f"{incident_id} is {inc['status']}. Run verification and wait for the indicator to recover.")
    with db() as con:
        inc = get_incident(con, incident_id)
        move(con, inc, "RESOLVED")
        closure = {"recovery": body.recovery, "error_budget_consumed": inc["error_budget_consumed"],
                   "closed_by": user.name}
        closure["closed_at"] = now_iso()
        history = json.loads(inc["closure_history"] or "[]") + [closure]   # never overwritten
        con.execute("UPDATE incidents SET closure=?, closure_history=? WHERE id=?",
                    (json.dumps(closure), json.dumps(history), incident_id))
        log(con, incident_id, "incident_resolved", user,
            f"{body.recovery}; budget consumed {inc['error_budget_consumed']:.2%}")
        cause = json.loads(inc["attributed_cause"]) if inc["attributed_cause"] else None
        if cause:  # Learn: record what to remember next time, without changing any rule automatically
            log(con, incident_id, "lesson_recorded", "learn-stage",
                f"{cause['object_kind']}/{cause['object_name']} {cause['field']} "
                f"({cause['previous_value']} -> {cause['current_value']}) caused this; "
                f"guard on that field and review rollback policy. Suggestion only: no rule was changed.")
        return {"status": "RESOLVED", **closure}


# ------------------------------------------------------------ manager view, collector, learn
@router.get("/budget")
def budget(user: User = Depends(current_user)):
    """Engineering manager view: error budget left and which incidents consumed it."""
    check(user, "view_incidents")
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT id, scenario, summary, status, severity, "
                                             "error_budget_consumed FROM incidents ORDER BY error_budget_consumed DESC")]
    used = sum(r["error_budget_consumed"] or 0 for r in rows)
    return {"window_days": load_config()["window_days"], "objective": load_config()["objective"],
            "consumed": round(used, 6), "remaining": round(max(0.0, 1 - used), 6),
            "note": "Each scenario is an independent five-minute window; consumption is summed for the demo.",
            "incidents": rows}


@router.get("/collector/status")
def collector_status(user: User = Depends(current_user)):
    check(user, "view_incidents")
    with db() as con:
        return collect.status(con)


@router.post("/collector/ingest/{scenario}")
def collector_ingest(scenario: str, user: User = Depends(current_user)):
    check(user, "manage_collector")
    if not (FIXTURES / f"scenario-{scenario}.compact.json").exists():
        raise ApiError(404, "NOT_FOUND", f"Fixture for scenario '{scenario}' not found", "Use A-H.")
    with db() as con:
        return collect.ingest(con, scenario)


class OutageBody(BaseModel):
    seconds: int = Field(90, ge=1, le=3600)


@router.post("/collector/outage")
def collector_outage(body: OutageBody, user: User = Depends(current_user)):
    check(user, "manage_collector")
    from app.core.store import now_iso
    with db() as con:
        out = collect.start_outage(con, body.seconds, now_iso())
        log(con, "COLLECTOR", "collector_degraded", user, f"outage injected for {body.seconds}s")
        return out


@router.post("/collector/recover")
def collector_recover(user: User = Depends(current_user)):
    check(user, "manage_collector")
    with db() as con:
        out = collect.recover(con, list("ABCDEFGH"))
        log(con, "COLLECTOR", "collector_recovered", user,
            f"replayed {out['replayed_late']}, ignored {out['duplicates_ignored']} duplicates")
        return out


class ReopenBody(BaseModel):
    reason: str = Field(min_length=1)


@router.post("/incidents/{incident_id}/reopen")
def reopen(incident_id: str, body: ReopenBody, user: User = Depends(current_user)):
    """A recovery that never worked: back to ATTRIBUTING. The earlier closure stays in closure_history."""
    check(user, "reopen_incident")
    with db() as con:
        inc = get_incident(con, incident_id)
        move(con, inc, "ATTRIBUTING")       # only RESOLVED may go back; anything else is 409
        con.execute("UPDATE incidents SET verified=0, failed_verifications=0, verification=NULL, "
                    "attributed_cause=NULL WHERE id=?", (incident_id,))
        log(con, incident_id, "incident_reopened", user,
            f"{body.reason} (previous closure kept: {inc['closure']})")
        return {"status": "ATTRIBUTING", "closure_history": json.loads(inc["closure_history"] or "[]")}
