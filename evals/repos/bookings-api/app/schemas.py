from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class BookingStatus(StrEnum):
    confirmed = "confirmed"
    cancelled = "cancelled"


class RoomIn(BaseModel):
    number: str = Field(min_length=1, max_length=10)
    capacity: int = Field(ge=1, le=10)
    nightly_rate: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    description: str | None = Field(default=None, max_length=200)


class RoomUpdate(BaseModel):
    nightly_rate: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    description: str | None = Field(default=None, max_length=200)


class RoomOut(RoomIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class GuestIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)


class GuestOut(GuestIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class BookingIn(BaseModel):
    room_id: int
    guest_id: int
    check_in: date
    check_out: date
    guests: int = Field(default=1, ge=1)


class BookingOut(BookingIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    total: Decimal
    status: BookingStatus
    created_on: datetime


class RevenueLine(BaseModel):
    room_number: str
    bookings: int
    nights: int
    revenue: Decimal


class RevenueReport(BaseModel):
    lines: list[RevenueLine]
    total: Decimal
