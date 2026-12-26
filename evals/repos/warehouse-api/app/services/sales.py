from decimal import Decimal

from sqlalchemy.orm import Session

from app.common.errors import conflict, get_or_404
from app.models import Product, SalesLine, SalesOrder, Warehouse
from app.schemas.orders import SalesIn
from app.services import pricing, stock


def create(db: Session, data: SalesIn) -> SalesOrder:
    get_or_404(db, Warehouse, data.warehouse_id, "Warehouse")
    order = SalesOrder(customer=data.customer, warehouse_id=data.warehouse_id, total=Decimal("0"))
    total = Decimal("0")
    for line in data.lines:
        product = get_or_404(db, Product, line.product_id, f"Product {line.product_id}")
        if product.discontinued:
            raise conflict(f"Product {product.sku} is discontinued")
        unit, line_total = pricing.line_price(product.unit_price, line.quantity)
        order.lines.append(
            SalesLine(product_id=product.id, quantity=line.quantity, unit_price=unit, line_total=line_total)
        )
        total += line_total
    order.total = total
    db.add(order)
    db.commit()
    return order


def ship(db: Session, order: SalesOrder) -> SalesOrder:
    if order.status != "open":
        raise conflict(f"A {order.status} order cannot be shipped")
    for line in order.lines:
        stock.record(db, line.product_id, order.warehouse_id, -line.quantity, "shipment", f"sale {order.id}")
    order.status = "shipped"
    db.commit()
    return order


def cancel(db: Session, order: SalesOrder) -> SalesOrder:
    if order.status != "open":
        raise conflict(f"A {order.status} order cannot be cancelled")
    order.status = "cancelled"
    db.commit()
    return order
