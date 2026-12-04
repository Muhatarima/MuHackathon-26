"""Anti-corruption layer: vendor formats and old/new names are translated here, once, at the boundary."""
import re

_SERVICE_RE = re.compile(r"[^a-z0-9]+")


def normalise_service(label: str) -> str:
    """'FX-Rates_Cache', 'fx_rates_cache' and 'fx-rates-cache' are the same service."""
    return _SERVICE_RE.sub("-", str(label).strip().lower()).strip("-")


_LINE = re.compile(r'^\[(?P<ts>[^\]]+)\] "(?P<method>\S+) (?P<path>\S+) (?P<proto>[^"]+)" (?P<status>\d{3}) (?P<flags>\S+)(?P<rest>.*)$')


def parse_access_log(text: str) -> dict | None:
    """Parse an Istio/Envoy-style TEXT access line (default Istio access log is text, not JSON).
    Returns None for a line that does not parse; the caller counts it as evidence unavailable."""
    m = _LINE.match(text.strip())
    if not m:
        return None
    kv = dict(re.findall(r"(\w+)=(\S+)", m.group("rest")))
    flags = m.group("flags")
    return {"timestamp": m.group("ts"), "method": m.group("method"), "path": m.group("path"),
            "status": int(m.group("status")), "response_flags": "" if flags == "-" else flags,
            "request_id": kv.get("req"), "trace_id": kv.get("trace"),
            "reporter": normalise_service(kv["reporter"]) if "reporter" in kv else None,
            "destination": normalise_service(kv["dst"]) if "dst" in kv else None,
            "extra": {k: v for k, v in kv.items() if k not in ("req", "trace", "reporter", "dst")}}


# RESPONSE_FLAGS x reporter -> (mechanism, plain meaning). The same 503 means different things
# depending on who reported it.
FLAG_MEANING = {
    "UO": ("upstream_overflow", "client-side circuit breaker / pool limit tripped in the caller's sidecar"),
    "UC": ("upstream_connection_termination", "upstream closed the connection"),
    "UT": ("upstream_timeout", "deadline exceeded (504)"),
    "UH": ("no_healthy_upstream", "outlier ejection or all endpoints unhealthy (caller side)"),
    "URX": ("retry_exhausted", "retry attempts or budget exhausted"),
    "UF": ("upstream_connection_failure", "could not connect upstream"),
    "RL": ("rate_limited", "local rate limit (status code is configurable, 429 by default)"),
    "": ("application_error", "no proxy flag: the application itself returned the error"),
}


def classify_status(entry: dict) -> dict:
    flag = entry.get("response_flags", "")
    mech, meaning = FLAG_MEANING.get(flag, ("unknown_flag", f"unrecognised flag {flag!r}"))
    return {"mechanism": mech, "flag": flag or "-", "meaning": meaning, "reporter": entry.get("reporter")}
