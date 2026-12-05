import os
import socket

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.config import settings
from app.database import Base, engine
from app.models import models  # noqa: F401  (registers the tables)
from app.routers import ai
from app.core.rbac import ApiError, api_error_handler
from app.core.routes import router as core_router
from app.core.agent_routes import router as agent_router
from app.core.store import db, ensure_seeded

Base.metadata.create_all(bind=engine)
ensure_seeded()

app = FastAPI(title="CHA-BAGAN OPS AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_origin_regex=r"https://cha-bagan-ops-frontend(-[a-z0-9-]+-haab4)?\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Instance"],
)

app.add_exception_handler(ApiError, api_error_handler)


@app.exception_handler(RequestValidationError)
async def validation_handler(_, exc: RequestValidationError):
    """Invalid input is always {error, message, detail}, never FastAPI's default shape."""
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(x) for x in first.get("loc", []) if x != "body")
    return JSONResponse(status_code=422, content={
        "error": "INVALID_INPUT", "message": f"Invalid input: {where or 'request'}",
        "detail": first.get("msg", "The request did not match the expected shape")})


INSTANCE_ID = os.environ.get("INSTANCE_ID") or socket.gethostname()


@app.middleware("http")
async def stamp_instance(request, call_next):
    resp = await call_next(request)
    resp.headers["X-Instance"] = INSTANCE_ID       # the UI shows which instance served the request
    return resp


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/healthz")
def healthz():
    """Liveness: the process is up."""
    return {"status": "ok", "instance": INSTANCE_ID}


@app.get("/readyz")
def readyz():
    """Readiness reflects dependencies: DB (required), telemetry backends, LLM breaker (degrades, never blocks)."""
    from app.adapters.registry import config as adapter_config, llm_breaker_state
    checks, ready = {}, True
    try:
        with db() as con:
            con.execute("SELECT 1").fetchone()
        checks["db"] = "ok"
    except Exception as exc:
        checks["db"], ready = f"down: {exc}", False
    cfg = adapter_config()
    live = [k for k in ("metrics", "logs", "traces") if cfg[k] == "live"]
    checks["telemetry_backends"] = "fixture (offline)" if not live else "live: " + ", ".join(live)
    for k in live:
        try:
            import httpx
            url = {"metrics": os.environ.get("PROMETHEUS_URL", "http://localhost:9090") + "/-/ready",
                   "logs": os.environ.get("LOKI_URL", "http://localhost:3100") + "/ready",
                   "traces": os.environ.get("TEMPO_URL", "http://localhost:3200") + "/ready"}[k]
            httpx.get(url, timeout=1.5).raise_for_status()
        except Exception:
            checks[f"{k}_backend"] = "down (degraded: fixtures still work)"
    checks["llm_breaker"] = llm_breaker_state()
    body = {"ready": ready, "instance": INSTANCE_ID, "checks": checks}
    return JSONResponse(status_code=200 if ready else 503, content=body)


@app.get("/instance")
def instance():
    return {"instance": INSTANCE_ID}


# Core router first: its RBAC-protected /incidents routes take precedence on overlapping paths.
app.include_router(core_router)
app.include_router(agent_router)
app.include_router(ai.router)
