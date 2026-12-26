from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class LineIn(BaseModel):
    product_id: int
    quantity: int = Field(gt=0, le=10_000)


def _no_repeats(lines: list[LineIn]) -> list[LineIn]:
    ids = [line.product_id for line in lines]
    if len(ids) != len(set(ids)):
        raise ValueError("each product may appear once")
    return lines


class PurchaseIn(BaseModel):
    supplier_id: int
    warehouse_id: int
    lines: list[LineIn] = Field(min_length=1, max_length=50)

    _unique = field_validator("lines")(_no_repeats)


class PurchaseLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: int
    quantity: int
    unit_cost: Decimal


class PurchaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    supplier_id: int
    warehouse_id: int
    status: str
    created_on: datetime
    lines: list[PurchaseLineOut]


class SalesIn(BaseModel):
    customer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    warehouse_id: int
    lines: list[LineIn] = Field(min_length=1, max_length=50)

    _unique = field_validator("lines")(_no_repeats)


class SalesLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: int
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class SalesOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer: str
    warehouse_id: int
    status: str
    total: Decimal
    created_on: datetime
    lines: list[SalesLineOut]
