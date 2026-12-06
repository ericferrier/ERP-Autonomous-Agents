from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.money import MoneyInput, from_cents
from service.models import Approval, Invoice, MatchResult

InvoiceStatus = Literal["PENDING", "MATCHED", "APPROVED", "PAID"]


class InvoiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    po_id: int = Field(gt=0)
    invoice_number: str = Field(min_length=1, max_length=64, examples=["INV-1001"])
    amount: MoneyInput = Field(examples=["625.00"])
    vendor_id: int | None = Field(
        default=None,
        gt=0,
        description="Optional; must equal the purchase order's vendor when provided.",
    )


class InvoiceResponse(BaseModel):
    id: int
    vendor_id: int
    po_id: int
    invoice_number: str
    amount: Decimal
    status: InvoiceStatus

    @classmethod
    def from_service(cls, invoice: Invoice) -> "InvoiceResponse":
        return cls(
            id=invoice.id,
            vendor_id=invoice.vendor_id,
            po_id=invoice.po_id,
            invoice_number=invoice.invoice_number,
            amount=from_cents(invoice.amount_cents),
            status=invoice.status,  # type: ignore[arg-type]
        )


class MatchSummary(BaseModel):
    received_value: Decimal
    previously_matched: Decimal
    available_before_match: Decimal
    partial_receipt_pending: bool = Field(
        description="True when some PO lines are not fully received yet.",
    )


class MatchResponse(BaseModel):
    invoice: InvoiceResponse
    match: MatchSummary

    @classmethod
    def from_service(cls, result: MatchResult) -> "MatchResponse":
        return cls(
            invoice=InvoiceResponse.from_service(result.invoice),
            match=MatchSummary(
                received_value=from_cents(result.received_value_cents),
                previously_matched=from_cents(result.previously_matched_cents),
                available_before_match=from_cents(result.available_before_match_cents),
                partial_receipt_pending=result.partial_receipt_pending,
            ),
        )


class GLEntryResponse(BaseModel):
    id: int
    invoice_id: int
    account_code: str
    debit: Decimal
    credit: Decimal
    posted_at: str


class ApprovalResponse(BaseModel):
    invoice: InvoiceResponse
    gl_entries: list[GLEntryResponse]
    total_debit: Decimal
    total_credit: Decimal

    @classmethod
    def from_service(cls, approval: Approval) -> "ApprovalResponse":
        return cls(
            invoice=InvoiceResponse.from_service(approval.invoice),
            gl_entries=[
                GLEntryResponse(
                    id=entry.id,
                    invoice_id=entry.invoice_id,
                    account_code=entry.account_code,
                    debit=from_cents(entry.debit_cents),
                    credit=from_cents(entry.credit_cents),
                    posted_at=entry.posted_at,
                )
                for entry in approval.gl_entries
            ],
            total_debit=from_cents(sum(entry.debit_cents for entry in approval.gl_entries)),
            total_credit=from_cents(sum(entry.credit_cents for entry in approval.gl_entries)),
        )
