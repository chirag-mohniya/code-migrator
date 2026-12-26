from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Sku = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9-]{3,20}$")]


class CategoryIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    parent_id: int | None = None


class CategoryOut(CategoryIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class SupplierIn(BaseModel):
    name: Name
    email: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)]
    lead_days: int = Field(7, ge=0, le=365)


class SupplierOut(SupplierIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    active: bool


class ProductIn(BaseModel):
    sku: Sku
    name: Name
    category_id: int
    supplier_id: int
    unit_cost: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    unit_price: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    reorder_level: int = Field(0, ge=0)
    reorder_quantity: int = Field(10, ge=1)

    @field_validator("unit_price")
    @classmethod
    def price_covers_cost(cls, value: Decimal, info) -> Decimal:
        cost = info.data.get("unit_cost")
        if cost is not None and value < cost:
            raise ValueError("unit_price must not be below unit_cost")
        return value


class ProductUpdate(BaseModel):
    name: Name | None = None
    unit_price: Decimal | None = Field(None, gt=0, max_digits=10, decimal_places=2)
    reorder_level: int | None = Field(None, ge=0)
    reorder_quantity: int | None = Field(None, ge=1)
    discontinued: bool | None = None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    sku: str
    name: str
    category_id: int
    supplier_id: int
    unit_cost: Decimal
    unit_price: Decimal
    reorder_level: int
    reorder_quantity: int
    discontinued: bool


class WarehouseIn(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9]{2,10}$")]
    name: Name


class WarehouseOut(WarehouseIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
