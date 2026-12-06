"""Framework-independent result and input types used by the P2P services.

Monetary values are integer cents throughout the service layer.
"""

from dataclasses import dataclass
from typing import Literal

ReceiptStatus = Literal["NOT_RECEIVED", "PARTIAL", "RECEIVED"]


@dataclass(frozen=True)
class NewLineItem:
    sku: str
    qty_ordered: int
    unit_cost_cents: int
    description: str | None = None


@dataclass(frozen=True)
class ReceiptLineInput:
    line_item_id: int
    quantity: int


@dataclass(frozen=True)
class LineItem:
    id: int
    sku: str
    description: str
    qty_ordered: int
    qty_received: int
    unit_cost_cents: int

    @property
    def qty_remaining(self) -> int:
        return self.qty_ordered - self.qty_received

    @property
    def line_total_cents(self) -> int:
        return self.qty_ordered * self.unit_cost_cents

    @property
    def received_value_cents(self) -> int:
        return self.qty_received * self.unit_cost_cents

    @property
    def receipt_status(self) -> ReceiptStatus:
        if self.qty_received == 0:
            return "NOT_RECEIVED"
        if self.qty_received < self.qty_ordered:
            return "PARTIAL"
        return "RECEIVED"


@dataclass(frozen=True)
class GoodsReceiptLine:
    line_item_id: int
    quantity: int


@dataclass(frozen=True)
class GoodsReceipt:
    id: int
    received_by: str
    received_at: str
    line_items: tuple[GoodsReceiptLine, ...]


@dataclass(frozen=True)
class PurchaseOrder:
    id: int
    vendor_id: int
    vendor_name: str
    status: str
    created_at: str
    line_items: tuple[LineItem, ...]
    receipts: tuple[GoodsReceipt, ...]

    @property
    def ordered_value_cents(self) -> int:
        return sum(line.line_total_cents for line in self.line_items)

    @property
    def received_value_cents(self) -> int:
        return sum(line.received_value_cents for line in self.line_items)

    @property
    def fully_received(self) -> bool:
        return all(line.qty_remaining == 0 for line in self.line_items)


@dataclass(frozen=True)
class Invoice:
    id: int
    vendor_id: int
    po_id: int
    invoice_number: str
    amount_cents: int
    status: str


@dataclass(frozen=True)
class MatchResult:
    invoice: Invoice
    received_value_cents: int
    previously_matched_cents: int
    partial_receipt_pending: bool

    @property
    def available_before_match_cents(self) -> int:
        return self.received_value_cents - self.previously_matched_cents


@dataclass(frozen=True)
class GLEntry:
    id: int
    invoice_id: int
    account_code: str
    debit_cents: int
    credit_cents: int
    posted_at: str


@dataclass(frozen=True)
class Approval:
    invoice: Invoice
    gl_entries: tuple[GLEntry, ...]
