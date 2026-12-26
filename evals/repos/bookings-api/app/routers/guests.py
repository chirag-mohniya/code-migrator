from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Guest
from app.schemas import GuestIn, GuestOut

router = APIRouter(prefix="/guests", tags=["guests"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=GuestOut)
def create_guest(data: GuestIn, db: Db):
    email = data.email.lower()
    if db.scalar(select(Guest.id).where(func.lower(Guest.email) == email)) is not None:
        raise HTTPException(409, "Email is already registered")
    guest = Guest(name=data.name.strip(), email=email)
    db.add(guest)
    db.commit()
    return guest


@router.get("/{guest_id}", response_model=GuestOut)
def get_guest(guest_id: int, db: Db):
    guest = db.get(Guest, guest_id)
    if guest is None:
        raise HTTPException(404, "Guest not found")
    return guest
