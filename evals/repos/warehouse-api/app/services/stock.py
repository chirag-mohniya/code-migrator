"""The stock ledger. Every change to stock goes through record(), so the no-negative-stock rule lives in one place."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.common.errors import conflict
from app.models import StockMovement

KINDS = {"receipt", "shipment", "adjustment", "transfer_in", "transfer_out"}


def on_hand(db: Session, product_id: int, warehouse_id: int) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0)).where(
            StockMovement.product_id == product_id, StockMovement.warehouse_id == warehouse_id
        )
    )
    return int(total)


def total_on_hand(db: Session, product_id: int) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0)).where(StockMovement.product_id == product_id)
    )
    return int(total)


def record(
    db: Session, product_id: int, warehouse_id: int, quantity: int, kind: str, reference: str = ""
) -> StockMovement:
    """Adds one movement. Stock may never go below zero in a warehouse."""
    if kind not in KINDS:
        raise ValueError(f"unknown movement kind {kind}")
    if quantity < 0 and on_hand(db, product_id, warehouse_id) + quantity < 0:
        raise conflict(f"Not enough stock of product {product_id} in warehouse {warehouse_id}")
    movement = StockMovement(
        product_id=product_id, warehouse_id=warehouse_id, quantity=quantity, kind=kind, reference=reference
    )
    db.add(movement)
    db.flush()
    return movement


def transfer(db: Session, product_id: int, source: int, target: int, quantity: int) -> list[StockMovement]:
    reference = f"transfer {source}->{target}"
    out = record(db, product_id, source, -quantity, "transfer_out", reference)
    into = record(db, product_id, target, quantity, "transfer_in", reference)
    return [out, into]
