from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.money import MoneyInput, from_cents, to_cents
from service.models import NewLineItem, PurchaseOrder, ReceiptLineInput, ReceiptStatus


class LineItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(min_length=1, max_length=64, examples=["SKU-9234"])
    qty_ordered: int = Field(gt=0, le=1_000_000, examples=[50])
    unit_cost: MoneyInput = Field(examples=["12.50"])
    description: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="Defaults to the catalog description for the SKU.",
    )

    def to_service(self) -> NewLineItem:
        return NewLineItem(
            sku=self.sku,
            qty_ordered=self.qty_ordered,
            unit_cost_cents=to_cents(self.unit_cost),
            description=self.description,
        )


class PurchaseOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_id: int = Field(gt=0, examples=[1])
    line_items: list[LineItemCreate] = Field(min_length=1, max_length=100)


class ReceiptLineCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_item_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)

    def to_service(self) -> ReceiptLineInput:
        return ReceiptLineInput(line_item_id=self.line_item_id, quantity=self.quantity)


class GoodsReceiptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    received_by: str = Field(min_length=1, max_length=100, examples=["warehouse-agent"])
    line_items: list[ReceiptLineCreate] = Field(min_length=1, max_length=100)


class LineItemResponse(BaseModel):
    id: int
    sku: str
    description: str
    qty_ordered: int
    qty_received: int
    qty_remaining: int
    unit_cost: Decimal
    line_total: Decimal
    received_value: Decimal
    receipt_status: ReceiptStatus


class GoodsReceiptLineResponse(BaseModel):
    line_item_id: int
    quantity: int


class GoodsReceiptResponse(BaseModel):
    id: int
    received_by: str
    received_at: str
    line_items: list[GoodsReceiptLineResponse]


class PurchaseOrderResponse(BaseModel):
    id: int
    vendor_id: int
    vendor_name: str
    status: Literal["DRAFT", "SUBMITTED", "RECEIVED", "CLOSED"]
    created_at: str
    ordered_value: Decimal
    received_value: Decimal
    fully_received: bool
    line_items: list[LineItemResponse]
    receipts: list[GoodsReceiptResponse]

    @classmethod
    def from_service(cls, po: PurchaseOrder) -> "PurchaseOrderResponse":
        return cls(
            id=po.id,
            vendor_id=po.vendor_id,
            vendor_name=po.vendor_name,
            status=po.status,  # type: ignore[arg-type]
            created_at=po.created_at,
            ordered_value=from_cents(po.ordered_value_cents),
            received_value=from_cents(po.received_value_cents),
            fully_received=po.fully_received,
            line_items=[
                LineItemResponse(
                    id=line.id,
                    sku=line.sku,
                    description=line.description,
                    qty_ordered=line.qty_ordered,
                    qty_received=line.qty_received,
                    qty_remaining=line.qty_remaining,
                    unit_cost=from_cents(line.unit_cost_cents),
                    line_total=from_cents(line.line_total_cents),
                    received_value=from_cents(line.received_value_cents),
                    receipt_status=line.receipt_status,
                )
                for line in po.line_items
            ],
            receipts=[
                GoodsReceiptResponse(
                    id=receipt.id,
                    received_by=receipt.received_by,
                    received_at=receipt.received_at,
                    line_items=[
                        GoodsReceiptLineResponse(
                            line_item_id=line.line_item_id,
                            quantity=line.quantity,
                        )
                        for line in receipt.line_items
                    ],
                )
                for receipt in po.receipts
            ],
        )
