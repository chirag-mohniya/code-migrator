from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.common.errors import conflict, get_or_404
from app.common.pagination import Paging
from app.database import get_db
from app.models import Product, Supplier
from app.schemas.catalog import ProductOut, SupplierIn, SupplierOut

router = APIRouter(prefix="/suppliers", tags=["suppliers"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=SupplierOut)
def create_supplier(data: SupplierIn, db: Db):
    supplier = Supplier(**data.model_dump())
    db.add(supplier)
    try:
        db.commit()
    except IntegrityError:
        raise conflict(f"Supplier {data.name} already exists")
    return supplier


@router.get("", response_model=list[SupplierOut])
def list_suppliers(db: Db, paging: Paging, active: bool | None = None):
    query = select(Supplier).order_by(Supplier.name)
    if active is not None:
        query = query.where(Supplier.active.is_(active))
    return db.scalars(query.offset(paging.offset).limit(paging.size)).all()


@router.get("/{supplier_id}", response_model=SupplierOut)
def get_supplier(supplier_id: int, db: Db):
    return get_or_404(db, Supplier, supplier_id, "Supplier")


@router.get("/{supplier_id}/products", response_model=list[ProductOut])
def supplier_products(supplier_id: int, db: Db):
    get_or_404(db, Supplier, supplier_id, "Supplier")
    return db.scalars(select(Product).where(Product.supplier_id == supplier_id).order_by(Product.sku)).all()


@router.post("/{supplier_id}/deactivate", response_model=SupplierOut)
def deactivate_supplier(supplier_id: int, db: Db):
    supplier = get_or_404(db, Supplier, supplier_id, "Supplier")
    supplier.active = False
    db.commit()
    return supplier
