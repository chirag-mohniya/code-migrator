from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.common.errors import conflict, get_or_404
from app.common.pagination import Paging
from app.database import get_db
from app.models import Category, Product, Supplier
from app.schemas.catalog import ProductIn, ProductOut, ProductUpdate
from app.services import pricing, stock

router = APIRouter(prefix="/products", tags=["products"])
Db = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=ProductOut)
def create_product(data: ProductIn, db: Db):
    get_or_404(db, Category, data.category_id, "Category")
    supplier = get_or_404(db, Supplier, data.supplier_id, "Supplier")
    if not supplier.active:
        raise conflict("Supplier is not active")
    product = Product(**data.model_dump())
    db.add(product)
    try:
        db.commit()
    except IntegrityError:
        raise conflict(f"SKU {data.sku} already exists")
    return product


@router.get("", response_model=list[ProductOut])
def list_products(
    db: Db,
    paging: Paging,
    category_id: int | None = None,
    supplier_id: int | None = None,
    search: Annotated[str | None, Query(min_length=2, max_length=50)] = None,
    include_discontinued: bool = False,
):
    query = select(Product).order_by(Product.sku)
    if category_id is not None:
        query = query.where(Product.category_id == category_id)
    if supplier_id is not None:
        query = query.where(Product.supplier_id == supplier_id)
    if search:
        query = query.where(Product.name.ilike(f"%{search}%") | Product.sku.ilike(f"%{search}%"))
    if not include_discontinued:
        query = query.where(Product.discontinued.is_(False))
    return db.scalars(query.offset(paging.offset).limit(paging.size)).all()


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Db):
    return get_or_404(db, Product, product_id, "Product")


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(product_id: int, data: ProductUpdate, db: Db):
    product = get_or_404(db, Product, product_id, "Product")
    changes = data.model_dump(exclude_unset=True)
    if "unit_price" in changes and changes["unit_price"] is not None and changes["unit_price"] < product.unit_cost:
        raise conflict("unit_price must not be below unit_cost")
    for name, value in changes.items():
        if value is not None:
            setattr(product, name, value)
    db.commit()
    return product


@router.get("/{product_id}/availability")
def availability(product_id: int, db: Db):
    product = get_or_404(db, Product, product_id, "Product")
    return {
        "product_id": product.id,
        "on_hand": stock.total_on_hand(db, product.id),
        "reorder_level": product.reorder_level,
        "margin_percent": str(pricing.margin_percent(product.unit_cost, product.unit_price)),
    }
