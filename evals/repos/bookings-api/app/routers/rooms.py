from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Booking, Room
from app.schemas import RoomIn, RoomOut, RoomUpdate

router = APIRouter(prefix="/rooms", tags=["rooms"])
Db = Annotated[Session, Depends(get_db)]


def find(db: Session, room_id: int) -> Room:
    room = db.get(Room, room_id)
    if room is None:
        raise HTTPException(404, "Room not found")
    return room


@router.post("", status_code=201, response_model=RoomOut)
def create_room(data: RoomIn, db: Db):
    room = Room(**data.model_dump())
    db.add(room)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, f"Room {data.number} already exists")
    return room


@router.get("", response_model=list[RoomOut])
def list_rooms(
    db: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    min_capacity: Annotated[int | None, Query(ge=1)] = None,
):
    query = select(Room).order_by(Room.number)
    if min_capacity is not None:
        query = query.where(Room.capacity >= min_capacity)
    return db.scalars(query.offset((page - 1) * size).limit(size)).all()


@router.get("/{room_id}", response_model=RoomOut)
def get_room(room_id: int, db: Db):
    return find(db, room_id)


@router.patch("/{room_id}", response_model=RoomOut)
def update_room(room_id: int, data: RoomUpdate, db: Db):
    room = find(db, room_id)
    # only fields present in the request change; an explicit null clears the description
    changes = data.model_dump(exclude_unset=True)
    if "nightly_rate" in changes and changes["nightly_rate"] is None:
        raise HTTPException(400, "nightly_rate cannot be null")
    for name, value in changes.items():
        setattr(room, name, value)
    db.commit()
    return room


@router.delete("/{room_id}", status_code=204)
def delete_room(room_id: int, db: Db):
    room = find(db, room_id)
    if db.scalar(select(Booking.id).where(Booking.room_id == room_id).limit(1)) is not None:
        raise HTTPException(409, "Room has bookings")
    db.delete(room)
    db.commit()
