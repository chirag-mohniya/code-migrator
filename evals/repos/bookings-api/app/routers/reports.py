from collections import defaultdict
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Booking
from app.schemas import BookingStatus, RevenueLine, RevenueReport

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/revenue", response_model=RevenueReport)
def revenue(db: Annotated[Session, Depends(get_db)]):
    query = select(Booking).options(joinedload(Booking.room)).where(Booking.status == BookingStatus.confirmed)
    by_room: dict[str, list[Booking]] = defaultdict(list)
    for booking in db.scalars(query):
        by_room[booking.room.number].append(booking)
    lines = [
        RevenueLine(
            room_number=number,
            bookings=len(items),
            nights=sum((b.check_out - b.check_in).days for b in items),
            revenue=sum(b.total for b in items),
        )
        for number, items in sorted(by_room.items())
    ]
    return RevenueReport(lines=lines, total=sum((line.revenue for line in lines), Decimal("0.00")))
