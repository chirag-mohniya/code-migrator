from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Booking
from app.schemas import BookingIn, BookingOut, BookingStatus
from app.services import bookings as service

router = APIRouter(prefix="/bookings", tags=["bookings"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=BookingOut)
def create_booking(data: BookingIn, db: Db):
    return service.create_booking(db, data)


@router.get("", response_model=list[BookingOut])
def list_bookings(db: Db, status: BookingStatus | None = None, room_id: int | None = None):
    query = select(Booking).order_by(Booking.check_in, Booking.id)
    if status is not None:
        query = query.where(Booking.status == status)
    if room_id is not None:
        query = query.where(Booking.room_id == room_id)
    return db.scalars(query).all()


@router.get("/{booking_id}", response_model=BookingOut)
def get_booking(booking_id: int, db: Db):
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise HTTPException(404, "Booking not found")
    return booking


@router.post("/{booking_id}/cancel", response_model=BookingOut)
def cancel_booking(booking_id: int, db: Db):
    return service.cancel_booking(db, booking_id)
