from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import Base, engine
from app.models import models  # noqa: F401  (registers the tables)
from app.agent.seed import seed_incidents
from app.routers import ai, agent
from app.core.rbac import ApiError, api_error_handler
from app.core.routes import router as core_router
from app.core.store import ensure_seeded

Base.metadata.create_all(bind=engine)
seed_incidents()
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


@app.get("/health")
def health():
    return {"status": "ok"}


# Core router first: its RBAC-protected /incidents routes take precedence on overlapping paths.
app.include_router(core_router)
app.include_router(ai.router)
app.include_router(agent.router)
