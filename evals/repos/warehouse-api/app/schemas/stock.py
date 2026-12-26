from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AdjustmentIn(BaseModel):
    product_id: int
    warehouse_id: int
    quantity: int = Field(description="Positive adds stock, negative removes it")
    reason: str = Field(min_length=3, max_length=60)

    @model_validator(mode="after")
    def not_zero(self):
        if self.quantity == 0:
            raise ValueError("quantity must not be zero")
        return self


class TransferIn(BaseModel):
    product_id: int
    from_warehouse_id: int
    to_warehouse_id: int
    quantity: int = Field(gt=0)

    @model_validator(mode="after")
    def different_warehouses(self):
        if self.from_warehouse_id == self.to_warehouse_id:
            raise ValueError("a transfer needs two different warehouses")
        return self


class MovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    product_id: int
    warehouse_id: int
    quantity: int
    kind: Literal["receipt", "shipment", "adjustment", "transfer_in", "transfer_out"]
    reference: str
    created_on: datetime


class LevelOut(BaseModel):
    product_id: int
    warehouse_id: int
    on_hand: int
