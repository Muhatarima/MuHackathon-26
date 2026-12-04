from typing import Type, List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.auth import get_current_user
from app.models.models import User

def make_crud_router(model, create_schema, update_schema, out_schema, prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[prefix.strip("/")])

    @router.post("/", response_model=out_schema)
    def create(data: create_schema, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
        obj = model(**data.model_dump(), owner_id=user.id)
        db.add(obj)
        db.commit()
        db.refresh(obj)
        return obj

    @router.get("/", response_model=List[out_schema])
    def list_all(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
        return db.query(model).filter(model.owner_id == user.id).all()

    @router.get("/{obj_id}", response_model=out_schema)
    def get_one(obj_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
        obj = db.query(model).filter(model.id == obj_id, model.owner_id == user.id).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Not found")
        return obj

    @router.put("/{obj_id}", response_model=out_schema)
    def update(obj_id: int, data: update_schema, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
        obj = db.query(model).filter(model.id == obj_id, model.owner_id == user.id).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Not found")
        for k, v in data.model_dump(exclude_unset=True).items():
            setattr(obj, k, v)
        db.commit()
        db.refresh(obj)
        return obj

    @router.delete("/{obj_id}")
    def delete(obj_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
        obj = db.query(model).filter(model.id == obj_id, model.owner_id == user.id).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Not found")
        db.delete(obj)
        db.commit()
        return {"deleted": True}

    return router