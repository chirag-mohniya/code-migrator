from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Product, SalesLine, SalesOrder, StockMovement
from app.services import pricing, reorder, stock

router = APIRouter(prefix="/reports", tags=["reports"])
Db = Annotated[Session, Depends(get_db)]


@router.get("/low-stock")
def low_stock(db: Db):
    found = reorder.low_stock(db)
    return [
        {
            "product_id": s.product_id, "sku": s.sku, "on_hand": s.on_hand,
            "reorder_level": s.reorder_level, "suggested_quantity": s.suggested_quantity,
        }
        for s in found
    ]  # fmt: skip


@router.get("/reorder-plan")
def reorder_plan(db: Db):
    grouped = reorder.by_supplier(reorder.low_stock(db))
    return [
        {"supplier_id": supplier_id, "lines": [{"product_id": s.product_id, "quantity": s.suggested_quantity} for s in items]}
        for supplier_id, items in sorted(grouped.items())
    ]


@router.get("/inventory-value")
def inventory_value(db: Db):
    total = Decimal("0")
    rows = []
    for product in db.scalars(select(Product).order_by(Product.sku)).all():
        have = stock.total_on_hand(db, product.id)
        value = (product.unit_cost * have).quantize(pricing.CENT)
        total += value
        rows.append({"sku": product.sku, "on_hand": have, "value": str(value)})
    return {"total": str(total.quantize(pricing.CENT)), "products": rows}


@router.get("/sales-summary")
def sales_summary(db: Db):
    shipped = db.execute(
        select(SalesLine.product_id, func.sum(SalesLine.quantity), func.sum(SalesLine.line_total))
        .join(SalesOrder, SalesOrder.id == SalesLine.order_id)
        .where(SalesOrder.status == "shipped")
        .group_by(SalesLine.product_id)
        .order_by(SalesLine.product_id)
    ).all()
    return [{"product_id": pid, "units": int(units), "revenue": str(revenue)} for pid, units, revenue in shipped]


@router.get("/movement-counts")
def movement_counts(db: Db):
    rows = db.execute(
        select(StockMovement.kind, func.count()).group_by(StockMovement.kind).order_by(StockMovement.kind)
    ).all()
    return {kind: count for kind, count in rows}
