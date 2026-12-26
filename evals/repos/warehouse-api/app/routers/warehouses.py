from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.common.errors import conflict, get_or_404
from app.database import get_db
from app.models import Warehouse
from app.schemas.catalog import WarehouseIn, WarehouseOut

router = APIRouter(prefix="/warehouses", tags=["warehouses"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=WarehouseOut)
def create_warehouse(data: WarehouseIn, db: Db):
    warehouse = Warehouse(**data.model_dump())
    db.add(warehouse)
    try:
        db.commit()
    except IntegrityError:
        raise conflict(f"Warehouse {data.code} already exists")
    return warehouse


@router.get("", response_model=list[WarehouseOut])
def list_warehouses(db: Db):
    return db.scalars(select(Warehouse).order_by(Warehouse.code)).all()


@router.get("/{warehouse_id}", response_model=WarehouseOut)
def get_warehouse(warehouse_id: int, db: Db):
    return get_or_404(db, Warehouse, warehouse_id, "Warehouse")
