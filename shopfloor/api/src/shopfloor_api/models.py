"""Request and response bodies."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

Sku = Annotated[str, Field(min_length=1, max_length=64)]


class OrderStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class OrderItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: Sku
    quantity: int = Field(ge=1, le=1000)


class CreateOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(min_length=1, max_length=64)
    items: list[OrderItemIn] = Field(min_length=1, max_length=50)

    @field_validator("items")
    @classmethod
    def _unique_skus(cls, items: list[OrderItemIn]) -> list[OrderItemIn]:
        skus = [item.sku for item in items]
        duplicates = sorted({sku for sku in skus if skus.count(sku) > 1})
        if duplicates:
            raise ValueError(f"duplicate skus: {', '.join(duplicates)}; combine quantities")
        return items


class OrderItem(BaseModel):
    sku: str
    quantity: int
    unit_price_cents: int


class CreateOrderResponse(BaseModel):
    id: UUID
    status: OrderStatus


class Order(BaseModel):
    id: UUID
    customer_id: str
    items: list[OrderItem]
    total_cents: int
    status: OrderStatus
    attempts: int
    created_at: datetime
    updated_at: datetime


class Product(BaseModel):
    model_config = ConfigDict(frozen=True)

    sku: str
    name: str
    price_cents: int
    active: bool
