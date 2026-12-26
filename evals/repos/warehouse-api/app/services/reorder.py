"""Which products need ordering again, and from whom."""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.services import stock


@dataclass
class Suggestion:
    product_id: int
    sku: str
    supplier_id: int
    on_hand: int
    reorder_level: int
    suggested_quantity: int


def low_stock(db: Session) -> list[Suggestion]:
    products = db.scalars(
        select(Product).where(Product.discontinued.is_(False), Product.reorder_level > 0).order_by(Product.sku)
    ).all()
    found = []
    for product in products:
        have = stock.total_on_hand(db, product.id)
        if have <= product.reorder_level:
            wanted = max(product.reorder_quantity, product.reorder_level * 2 - have)
            found.append(Suggestion(product.id, product.sku, product.supplier_id, have, product.reorder_level, wanted))
    return found


def by_supplier(suggestions: list[Suggestion]) -> dict[int, list[Suggestion]]:
    grouped = defaultdict(list)
    for item in suggestions:
        grouped[item.supplier_id].append(item)
    return dict(grouped)
