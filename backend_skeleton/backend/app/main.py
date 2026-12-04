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
from app.core.store import ensure_seeded

Base.metadata.create_all(bind=engine)
ensure_seeded()

app = FastAPI(title="CHA-BAGAN OPS AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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


@app.get("/health")
def health():
    return {"status": "ok"}


# Core router first: its RBAC-protected /incidents routes take precedence on overlapping paths.
app.include_router(core_router)
app.include_router(agent_router)
app.include_router(ai.router)
