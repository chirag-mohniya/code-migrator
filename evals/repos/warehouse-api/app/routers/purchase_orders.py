from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.errors import get_or_404
from app.common.pagination import Paging
from app.database import get_db
from app.models import PurchaseOrder
from app.schemas.orders import PurchaseIn, PurchaseOut
from app.services import purchasing

router = APIRouter(prefix="/purchase-orders", tags=["purchasing"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=PurchaseOut)
def create_order(data: PurchaseIn, db: Db):
    return purchasing.create(db, data)


@router.get("", response_model=list[PurchaseOut])
def list_orders(db: Db, paging: Paging, status: Literal["draft", "sent", "received", "cancelled"] | None = None):
    query = select(PurchaseOrder).order_by(PurchaseOrder.id)
    if status:
        query = query.where(PurchaseOrder.status == status)
    return db.scalars(query.offset(paging.offset).limit(paging.size)).all()


@router.get("/{order_id}", response_model=PurchaseOut)
def get_order(order_id: int, db: Db):
    return get_or_404(db, PurchaseOrder, order_id, "Purchase order")


@router.post("/{order_id}/send", response_model=PurchaseOut)
def send_order(order_id: int, db: Db):
    return purchasing.move(db, get_or_404(db, PurchaseOrder, order_id, "Purchase order"), "sent")


@router.post("/{order_id}/receive", response_model=PurchaseOut)
def receive_order(order_id: int, db: Db):
    return purchasing.move(db, get_or_404(db, PurchaseOrder, order_id, "Purchase order"), "received")


@router.post("/{order_id}/cancel", response_model=PurchaseOut)
def cancel_order(order_id: int, db: Db):
    return purchasing.move(db, get_or_404(db, PurchaseOrder, order_id, "Purchase order"), "cancelled")
