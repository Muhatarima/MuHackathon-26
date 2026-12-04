"""Attribution by mechanism, not recency.

Input is plain evidence gathered through the ports. Output names the verdict, every candidate with the
share of failures it explains, what was ruled out and why, every source searched, and what is missing.
No scenario letter or record ID is used anywhere; everything is read from the data.
"""
import re
from datetime import datetime, timedelta

from app.domain.acl import classify_status, normalise_service, parse_access_log
from app.domain import slo

PAGE_BURN = 14.4
BAR = 50
FIELD_MECH = [
    (re.compile(r"maxconnections|http1maxpendingrequests|connectionpool", re.I), "upstream_overflow"),
    (re.compile(r"retries|attempts|retrybudget", re.I), "retry_exhausted"),
    (re.compile(r"rate_?limit|tokens_per_fill", re.I), "rate_limited"),
    (re.compile(r"outlier|ejection", re.I), "no_healthy_upstream"),
    (re.compile(r"timeout", re.I), "upstream_timeout"),
    (re.compile(r"canary", re.I), "canary_regression"),
]
APP_SOURCES = {"feature_flags", "k8s_audit"}
APP_KINDS = {"Deployment", "FeatureFlag", "ConfigMap"}
TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"service", "config", "enabled", "the", "for", "all", "true", "false", "of", "and", "in"}


def _tokens(text: str) -> set:
    return {t for t in TOKEN.findall(str(text).lower().replace("_", " ").replace("-", " ")) if t not in STOP and len(t) > 2}


def change_mechanism(ch: dict):
    if ch.get("source") in APP_SOURCES or ch.get("object_kind") in APP_KINDS:
        return "application_error"
    for rx, mech in FIELD_MECH:
        if rx.search(ch.get("field", "")):
            return mech
    return None


def _ts(s):
    return datetime.fromisoformat(s) if s else None


def failures(access_lines: list[dict]) -> list[dict]:
    out = []
    for a in access_lines:
        e = parse_access_log(a["text"])
        if e is None or not (e["status"] >= 500 or e["status"] == 429):
            continue
        e = {**e, "id": a["id"], **classify_status(e)}
        out.append(e)
    return out


def _server_side(e):  # an application error is counted once, at the reporter that is the destination
    return e["reporter"] == e["destination"]


def classify(fails: list[dict]) -> dict:
    counted = [e for e in fails if e["mechanism"] != "application_error" or _server_side(e)]
    by = {}
    for e in counted:
        by.setdefault(e["mechanism"], []).append(e)
    total = len(counted)
    both = {}
    for e in fails:
        if e["mechanism"] == "application_error":
            both.setdefault(e["destination"], set()).add("server" if _server_side(e) else "client")
    return {"total": total, "by_mechanism": by,
            "shares": {m: len(v) / total for m, v in by.items()} if total else {},
            "app_errors_at_both_reporters": sorted(d for d, s in both.items() if s == {"server", "client"})}


def _find_reverts(changes):
    rev = {}
    for c in changes:
        for o in changes:
            if o is not c and (o["object_name"], o["field"]) == (c["object_name"], c["field"]) \
                    and o["current_value"] == c["previous_value"] and o["previous_value"] == c["current_value"] \
                    and _ts(c["committed_at"]) > _ts(o["committed_at"]):
                rev[c["id"]] = o["id"]
    return rev


def _app_text(app_logs, access_lines, spans):
    parts = [l["message"] for l in app_logs] + [a["text"] for a in access_lines]
    parts += [str(v) for s in spans for v in s.get("attributes", {}).values()]
    return " ".join(parts)


def _group(changes):
    groups = {}
    for c in changes:
        groups.setdefault((c["commit_sha"], c["object_name"]), []).append(c)
    return list(groups.values())


def groups_alerts(graph_edges, alerting):
    """One incident for an alert storm: the deepest unhealthy dependency shared by the alerting services."""
    deps = {}
    for a, b in graph_edges:
        deps.setdefault(a, set()).add(b)

    def closure(s, seen=None):
        seen = seen if seen is not None else set()
        for d in deps.get(s, ()):
            if d not in seen:
                seen.add(d)
                closure(d, seen)
        return seen
    alerting = set(alerting)
    unhealthy_roots = [s for s in alerting if not (closure(s) & alerting)]
    reach = {r: {a for a in alerting if r == a or r in closure(a)} for r in unhealthy_roots}
    root = max(reach, key=lambda r: len(reach[r])) if reach else None
    return {"root": root, "grouped": sorted(reach.get(root, set())), "collapsed_alerts": len(reach.get(root, set())),
            "ungrouped": sorted(alerting - reach.get(root, set()))}


def attribute(ev: dict) -> dict:
    """ev: metrics, access_logs, app_logs, spans, changes_report, gaps, graph, alerting, window."""
    objective = ev.get("objective", 0.999)
    fails = failures(ev.get("access_logs", []))
    cls = classify(fails)
    shares = cls["shares"]
    report = ev["changes_report"]
    changes = report["changes"]
    searched = [{"source": k, "available": v.get("available", True), "count": v.get("count", 0), "note": v.get("note", "")}
                for k, v in report["sources"].items()]
    win_start, win_end = _ts(ev["window"]["start"]), _ts(ev["window"]["end"])
    times = [_ts(e["timestamp"]) for e in fails if e.get("timestamp")]
    first_error = min(times) if times else win_start
    reverts = _find_reverts(changes)
    text = _app_text(ev.get("app_logs", []), ev.get("access_logs", []), ev.get("spans", []))
    text_tokens = _tokens(text)
    metrics = ev.get("metrics", [])

    candidates = []
    for grp in _group([c for c in changes if c["id"] not in reverts]):
        ch = grp[0]
        mech = change_mechanism(ch)
        entry = {"change_id": ch["id"], "object_kind": ch["object_kind"], "object_name": ch["object_name"],
                 "field": ch["field"], "previous_value": ch["previous_value"], "current_value": ch["current_value"],
                 "commit_sha": ch["commit_sha"], "author": ch["author"], "actor_type": ch.get("actor_type", "human"),
                 "source": ch.get("source", "git"), "committed_at": ch["committed_at"], "merged_at": ch.get("merged_at"),
                 "synced_at": ch.get("synced_at"), "message": ch.get("message", ""), "change_record": ch.get("change_record"),
                 "targeted": False, "also_changed": [{"field": o["field"], "previous_value": o["previous_value"], "current_value": o["current_value"]}
                                  for o in grp[1:]], "mechanism": mech, "score": 0, "explains_share": 0.0, "reasons": []}
        if mech is None:
            entry["reasons"].append(f"field class '{ch['field']}' is not linked to any failure mechanism "
                                    f"(observed: {', '.join(sorted(shares)) or 'none'})")
        else:
            share = shares.get(mech, 0.0)
            entry["explains_share"] = round(share, 3)
            dst_hit = any(e["destination"] == normalise_service(ch["object_name"]) for e in cls["by_mechanism"].get(mech, []))
            aff = len(_tokens(ch["object_name"] + " " + ch["field"]) & text_tokens)
            if mech == "application_error":
                targeted = aff >= 2 or normalise_service(ch["object_name"]) in cls["app_errors_at_both_reporters"]
                if targeted:
                    entry["reasons"].append(f"failure text mentions {aff} terms from this change")
                elif ch.get("object_kind") == "Deployment" and normalise_service(ch["object_name"]) in cls["app_errors_at_both_reporters"]:
                    targeted = True
            else:
                targeted = dst_hit
                if dst_hit:
                    entry["reasons"].append(f"{mech} failures target {ch['object_name']}")
            entry["targeted"] = bool(targeted)
            entry["score"] = round(share * 100 * (1.0 if targeted else 0.25), 1)
            if share:
                entry["reasons"].append(f"explains {share:.0%} of classified failures ({mech})")
            else:
                entry["reasons"].append(f"no {mech} failures were observed")
            if not targeted:
                entry["reasons"].append("failures do not point at this object")
            sync = _ts(ch.get("synced_at"))
            if sync and sync > first_error and not (win_start <= _ts(ch["committed_at"]) <= win_end and sync <= win_end):
                entry["score"] *= 0.2
                entry["reasons"].append("had not synced when the first error occurred")
            age = (first_error - _ts(ch["committed_at"])).total_seconds() / 60
            entry["minutes_before_first_error"] = round(age)
            if age > 60 and mech == "upstream_overflow":
                conc = {m["labels"].get("period"): m["value"] for m in metrics if m["name"] == "offered_concurrency"}
                lim = next((m["value"] for m in metrics if m["name"] == "connection_limit"), None)
                if lim and conc.get("peak", 0) >= lim > conc.get("off_peak", lim + 1):
                    entry["latent"] = {"limit": lim, "off_peak": conc["off_peak"], "peak": conc["peak"]}
                    entry["reasons"].append(f"latent: the limit ({lim}) only binds at peak (offered {conc['peak']} vs {conc['off_peak']} off peak)")
        candidates.append(entry)

    candidates.sort(key=lambda c: (c["score"], c["committed_at"]), reverse=True)
    top = candidates[0] if candidates else None
    primary = top if top and top["score"] >= BAR else None
    for c in candidates:
        if c is primary:
            c["role"] = "primary"
        elif c["score"] >= 15 and c["explains_share"] > 0 and c["targeted"] and primary:
            c["role"] = "contributing"
        else:
            c["role"] = "ruled_out"
            age = c.get("minutes_before_first_error")
            c["ruled_out_because"] = "; ".join(c["reasons"]) + (f" (changed {age} min before the first error)" if age is not None else "")
    ruled_out = [{"change_id": c["change_id"], "object": f"{c['object_kind']}/{c['object_name']}", "reason": c["ruled_out_because"]}
                 for c in candidates if c["role"] == "ruled_out"]

    # gaps relevant to the window or to any change time
    missing = []
    for g in ev.get("gaps", []):
        gs, ge = _ts(g["start"]), _ts(g["end"])
        if ge >= win_start - timedelta(minutes=10) and gs <= win_end:
            missing.append({"source": g["source"], "kind": g["kind"], "detail": g.get("detail", "")})
    for src in searched:
        if not src["available"]:
            missing.append({"source": src["source"], "kind": "source_unavailable", "detail": src["note"]})

    slis = {"availability": slo.availability_from_metrics(metrics, objective),
            "latency": slo.latency_slis(metrics)}
    latency_firing = [l for l in slis["latency"] if l["firing"]]
    burn = slis["availability"]["burn_rate"]
    slow_pods = [m["labels"]["pod"] for m in metrics if m["name"] == "pod_request_duration_p99_ms" and m["value"] > 1000]
    probes_green = bool(slow_pods) and all(m["value"] == 1 for m in metrics if m["name"] == "kube_pod_probe_success")

    dep = None
    mo = re.search(r"dependency=([\w-]+)", text)
    if mo:
        dep = mo.group(1)
    storm = groups_alerts(ev["graph"]["edges"], ev["alerting"]) if ev.get("graph") and len(ev.get("alerting", [])) >= 5 else None

    discr = None
    top_mechs = sorted(shares.items(), key=lambda kv: -kv[1])[:2]
    if len(top_mechs) == 2 and top_mechs[1][1] >= 0.1:
        from app.domain.acl import FLAG_MEANING
        flag_of = {m: (f or "-") for f, (m, _) in FLAG_MEANING.items()}
        a, b = top_mechs
        discr = (f"{a[0]} ({flag_of.get(a[0], '?')} at the reporting sidecar, {a[1]:.0%}) points at a proxy limit at the source; "
                 f"{b[0]} ({flag_of.get(b[0], '?')}, {b[1]:.0%}) points elsewhere; the flags and the reporters tell them apart")

    if storm and storm["root"]:
        verdict, why = "single_upstream_cause", f"{len(ev['alerting'])} alerting services share one unhealthy upstream: {storm['root']}"
    elif primary:
        verdict, why = "attributed", f"{primary['object_kind']}/{primary['object_name']} {primary['field']} explains {primary['explains_share']:.0%} of classified failures"
    elif latency_firing and slow_pods and burn < 1:
        verdict, why = "gray_failure", "latency SLI is firing while availability is within budget; probes are green"
    elif cls["app_errors_at_both_reporters"] and dep:
        verdict, why = "cause_outside_mesh", f"genuine application errors at both reporters; no mesh change explains them; upstream dependency {dep}"
    elif not fails or missing:
        verdict, why = "insufficient_evidence", "the evidence does not support a cause"
    else:
        verdict, why = "insufficient_evidence", "no change explains the observed failures"

    if verdict == "insufficient_evidence":
        severity, sev_why = "UNATTRIBUTED", "detected, but the evidence does not support a cause"
    elif burn >= PAGE_BURN:
        severity, sev_why = "SEV-1", f"availability burn {burn:.1f}x is above the page threshold {PAGE_BURN}x"
    elif latency_firing or slow_pods:
        severity, sev_why = "SEV-2", "confined to some routes and pods; availability within budget"
    else:
        severity, sev_why = "SEV-3", "no measured user-visible impact"

    blast = {"routes": [l["route"] for l in latency_firing], "pods": slow_pods,
             "destinations": sorted({e["destination"] for e in fails if e.get("destination")}),
             "services_alerting": ev.get("alerting", [])}
    evidence_ids = []
    if primary:
        evidence_ids = [e["id"] for e in cls["by_mechanism"].get(primary["mechanism"], [])[:3]]
        evidence_ids += [m["id"] for m in metrics if m["name"].startswith("upstream_") and "overflow" in m["name"]][:2]
        if primary["mechanism"] == "application_error":
            evidence_ids += [l["id"] for l in ev.get("app_logs", [])[:2]]
    elif dep:
        evidence_ids = [l["id"] for l in ev.get("app_logs", []) if f"dependency={dep}" in l["message"]][:3]
        evidence_ids += [m["id"] for m in metrics if m["labels"].get("dependency") == dep][:2]
    elif storm:
        evidence_ids = [l["id"] for l in ev.get("app_logs", []) if l["service"] == storm["root"]][:2]
    elif slow_pods:
        evidence_ids = [m["id"] for m in metrics if m["name"] == "pod_request_duration_p99_ms" and m["value"] > 1000]
    return {
        "verdict": verdict, "verdict_reason": why,
        "confidence": {"attributed": "supported", "single_upstream_cause": "supported", "gray_failure": "supported",
                       "cause_outside_mesh": "supported"}.get(verdict, "insufficient"),
        "classified_failures": {"total": cls["total"], "shares": {k: round(v, 3) for k, v in shares.items()},
                                "by_flag": {m: len(v) for m, v in cls["by_mechanism"].items()}},
        "primary": primary, "candidates": candidates, "ruled_out": ruled_out, "discriminator": discr,
        "reverts": reverts, "sources_searched": searched, "missing_evidence": missing,
        "upstream_dependency": dep if verdict == "cause_outside_mesh" else None,
        "mesh_changes_exonerated": [{"change_id": c["change_id"], "reason": c["reasons"][0]} for c in candidates
                                    if verdict == "cause_outside_mesh" and c["source"] in ("git", "gitops")],
        "alert_group": storm, "slis": slis, "severity": severity, "severity_reason": sev_why, "blast_radius": blast,
        "evidence_ids": sorted(set(evidence_ids)), "app_errors_at_both_reporters": cls["app_errors_at_both_reporters"]}
