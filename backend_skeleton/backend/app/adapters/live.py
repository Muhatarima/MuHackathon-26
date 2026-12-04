"""Live adapters for the local Docker stack: Prometheus (PromQL), Loki (LogQL), Tempo (traces).

Each needs the stack from infra/docker-compose.yml. Contract tests skip when the endpoint is unreachable.
They share the port signatures with the fixture adapters, so the domain cannot tell them apart.
"""
import json
import os

import httpx

from app.domain.acl import normalise_service


def _get(url, params=None, timeout=5.0):
    r = httpx.get(url, params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


class PrometheusMetrics:
    def __init__(self, base=None): self.base = base or os.environ.get("PROMETHEUS_URL", "http://localhost:9090")

    def query(self, name=None, labels=None):
        sel = ",".join(f'{k}="{v}"' for k, v in (labels or {}).items())
        promql = f"{name or '{__name__=~\".+\"}'}{{{sel}}}" if name else f'{{__name__=~".+"{"," + sel if sel else ""}}}'
        data = _get(f"{self.base}/api/v1/query", {"query": promql})
        return [{"id": f"PROM-{i + 1:03d}", "name": r["metric"].get("__name__", name), "labels": {k: v for k, v in r["metric"].items() if k != "__name__"},
                 "value": float(r["value"][1]), "query": promql} for i, r in enumerate(data["data"]["result"])]


class LokiLogs:
    def __init__(self, base=None): self.base = base or os.environ.get("LOKI_URL", "http://localhost:3100")

    def query(self, service=None, flag=None, limit=200):
        logql = '{job=~".+"}' if not service else f'{{service="{normalise_service(service)}"}}'
        if flag:
            logql += f" |= \" {flag} \""
        data = _get(f"{self.base}/loki/api/v1/query_range", {"query": logql, "limit": limit})
        out = []
        for stream in data["data"]["result"]:
            for ts, line in stream["values"]:
                out.append({"id": f"LOKI-{len(out) + 1:04d}", "text": line, "kind": "access", "query": logql})
        return out


class TempoTraces:
    def __init__(self, base=None): self.base = base or os.environ.get("TEMPO_URL", "http://localhost:3200")

    def spans(self, trace_id=None, service=None):
        if not trace_id:
            return []
        data = _get(f"{self.base}/api/traces/{trace_id}")
        out = []
        for b in data.get("batches", []):
            svc = next((a["value"]["stringValue"] for a in b["resource"]["attributes"] if a["key"] == "service.name"), "?")
            for ss in b.get("scopeSpans", []):
                for sp in ss["spans"]:
                    out.append({"id": sp["spanId"], "trace_id": trace_id, "span_id": sp["spanId"], "service": svc,
                                "span_kind": sp.get("kind"), "status_code": sp.get("status", {}).get("code"), "attributes": {}})
        return out
