"""Assemble the attribution input from raw tool results (pure)."""


def evidence_from(raw: dict) -> dict:
    logs = raw.get("logs", [])
    rep = raw.get("_changes_report") or {"sources": {}, "changes": []}
    ctx = rep.get("context", {})
    return {"metrics": raw.get("metrics", []), "access_logs": [l for l in logs if l.get("kind") == "access"],
            "app_logs": [l for l in logs if l.get("kind") == "app"], "spans": raw.get("spans", []),
            "changes_report": rep, "gaps": ctx.get("gaps", []), "graph": ctx.get("graph"),
            "alerting": ctx.get("alerting", []), "window": ctx.get("window")}
