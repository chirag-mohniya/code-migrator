from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.errors import get_or_404
from app.common.pagination import Paging
from app.database import get_db
from app.models import Product, StockMovement, Warehouse
from app.schemas.stock import AdjustmentIn, LevelOut, MovementOut, TransferIn
from app.services import stock

router = APIRouter(prefix="/stock", tags=["stock"])
Db = Annotated[Session, Depends(get_db)]


@router.get("/levels", response_model=LevelOut)
def level(product_id: int, warehouse_id: int, db: Db):
    get_or_404(db, Product, product_id, "Product")
    get_or_404(db, Warehouse, warehouse_id, "Warehouse")
    return LevelOut(
        product_id=product_id, warehouse_id=warehouse_id, on_hand=stock.on_hand(db, product_id, warehouse_id)
    )


@router.post("/adjustments", status_code=201, response_model=MovementOut)
def adjust(data: AdjustmentIn, db: Db):
    get_or_404(db, Product, data.product_id, "Product")
    get_or_404(db, Warehouse, data.warehouse_id, "Warehouse")
    movement = stock.record(db, data.product_id, data.warehouse_id, data.quantity, "adjustment", data.reason)
    db.commit()
    return movement


@router.post("/transfers", status_code=201, response_model=list[MovementOut])
def move_stock(data: TransferIn, db: Db):
    get_or_404(db, Product, data.product_id, "Product")
    get_or_404(db, Warehouse, data.from_warehouse_id, "Warehouse")
    get_or_404(db, Warehouse, data.to_warehouse_id, "Warehouse")
    movements = stock.transfer(db, data.product_id, data.from_warehouse_id, data.to_warehouse_id, data.quantity)
    db.commit()
    return movements


@router.get("/movements", response_model=list[MovementOut])
def movements(db: Db, paging: Paging, product_id: int | None = None, warehouse_id: int | None = None):
    query = select(StockMovement).order_by(StockMovement.id)
    if product_id is not None:
        query = query.where(StockMovement.product_id == product_id)
    if warehouse_id is not None:
        query = query.where(StockMovement.warehouse_id == warehouse_id)
    return db.scalars(query.offset(paging.offset).limit(paging.size)).all()
