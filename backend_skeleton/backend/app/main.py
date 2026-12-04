from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import Base, engine
from app.models.models import Item
from app.schemas.schemas import ItemCreate, ItemUpdate, ItemOut
from app.crud import make_crud_router
from app.routers import ai

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Hackathon API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health")
def health():
    return {"status": "ok"}

# Example: Item er jonno auto CRUD. Hackathon e eta replace/delete korbe.
app.include_router(make_crud_router(Item, ItemCreate, ItemUpdate, ItemOut, "/items"))

# AI route
app.include_router(ai.router)