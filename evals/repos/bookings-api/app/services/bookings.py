from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Booking, Guest, Room
from app.schemas import BookingIn, BookingStatus
from app.services.pricing import stay_total

MAX_NIGHTS = 30


def create_booking(db: Session, data: BookingIn) -> Booking:
    if data.check_out <= data.check_in:
        raise HTTPException(400, "check_out must be after check_in")
    if (data.check_out - data.check_in).days > MAX_NIGHTS:
        raise HTTPException(400, f"A stay cannot be longer than {MAX_NIGHTS} nights")
    room = db.get(Room, data.room_id, with_for_update=True)
    if room is None:
        raise HTTPException(404, "Room not found")
    if db.get(Guest, data.guest_id) is None:
        raise HTTPException(404, "Guest not found")
    if data.guests > room.capacity:
        raise HTTPException(400, f"Room {room.number} holds {room.capacity} guests")
    # a stay may start on the day another one ends
    clash = db.scalar(
        select(Booking.id).where(
            Booking.room_id == room.id,
            Booking.status == BookingStatus.confirmed,
            Booking.check_in < data.check_out,
            Booking.check_out > data.check_in,
        ).limit(1)
    )
    if clash is not None:
        raise HTTPException(409, "Room is already booked for these dates")
    booking = Booking(
        **data.model_dump(),
        total=stay_total(room.nightly_rate, data.check_in, data.check_out),
        status=BookingStatus.confirmed,
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return booking


def cancel_booking(db: Session, booking_id: int) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise HTTPException(404, "Booking not found")
    if booking.status == BookingStatus.cancelled:
        raise HTTPException(409, "Booking is already cancelled")
    booking.status = BookingStatus.cancelled
    db.commit()
    return booking
