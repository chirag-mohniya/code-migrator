from sqlalchemy.orm import Session

from app.common.errors import bad_request, conflict, get_or_404
from app.models import Product, PurchaseLine, PurchaseOrder, Supplier, Warehouse
from app.schemas.orders import PurchaseIn
from app.services import stock

NEXT = {"draft": {"sent", "cancelled"}, "sent": {"received", "cancelled"}}


def create(db: Session, data: PurchaseIn) -> PurchaseOrder:
    supplier = get_or_404(db, Supplier, data.supplier_id, "Supplier")
    if not supplier.active:
        raise conflict("Supplier is not active")
    get_or_404(db, Warehouse, data.warehouse_id, "Warehouse")
    order = PurchaseOrder(supplier_id=supplier.id, warehouse_id=data.warehouse_id)
    for line in data.lines:
        product = get_or_404(db, Product, line.product_id, f"Product {line.product_id}")
        if product.supplier_id != supplier.id:
            raise bad_request(f"Product {product.sku} is not sold by this supplier")
        if product.discontinued:
            raise conflict(f"Product {product.sku} is discontinued")
        order.lines.append(PurchaseLine(product_id=product.id, quantity=line.quantity, unit_cost=product.unit_cost))
    db.add(order)
    db.commit()
    return order


def move(db: Session, order: PurchaseOrder, status: str) -> PurchaseOrder:
    if status not in NEXT.get(order.status, set()):
        raise conflict(f"A {order.status} order cannot become {status}")
    if status == "received":
        for line in order.lines:
            stock.record(db, line.product_id, order.warehouse_id, line.quantity, "receipt", f"purchase {order.id}")
    order.status = status
    db.commit()
    return order
