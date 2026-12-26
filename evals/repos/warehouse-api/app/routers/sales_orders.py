from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.errors import get_or_404
from app.common.pagination import Paging
from app.database import get_db
from app.models import SalesOrder
from app.schemas.orders import SalesIn, SalesOut
from app.services import sales

router = APIRouter(prefix="/sales-orders", tags=["sales"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=SalesOut)
def create_order(data: SalesIn, db: Db):
    return sales.create(db, data)


@router.get("", response_model=list[SalesOut])
def list_orders(db: Db, paging: Paging, status: Literal["open", "shipped", "cancelled"] | None = None):
    query = select(SalesOrder).order_by(SalesOrder.id)
    if status:
        query = query.where(SalesOrder.status == status)
    return db.scalars(query.offset(paging.offset).limit(paging.size)).all()


@router.get("/{order_id}", response_model=SalesOut)
def get_order(order_id: int, db: Db):
    return get_or_404(db, SalesOrder, order_id, "Sales order")


@router.post("/{order_id}/ship", response_model=SalesOut)
def ship_order(order_id: int, db: Db):
    return sales.ship(db, get_or_404(db, SalesOrder, order_id, "Sales order"))


@router.post("/{order_id}/cancel", response_model=SalesOut)
def cancel_order(order_id: int, db: Db):
    return sales.cancel(db, get_or_404(db, SalesOrder, order_id, "Sales order"))
