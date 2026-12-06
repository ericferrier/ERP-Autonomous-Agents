import aiosqlite
from fastapi import APIRouter, Depends, Path, status

from app.api.dependencies import get_database
from app.api.responses import ERROR_RESPONSES
from app.schemas.invoices import (
    ApprovalResponse,
    InvoiceCreate,
    InvoiceResponse,
    MatchResponse,
)
from app.schemas.money import to_cents
from service import invoice, ledger

router = APIRouter(prefix="/invoices", tags=["invoices"], responses=ERROR_RESPONSES)

InvoiceId = Path(gt=0, description="Invoice id")


@router.post(
    "",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_invoice",
)
async def create_invoice(
    body: InvoiceCreate,
    database: aiosqlite.Connection = Depends(get_database),
) -> InvoiceResponse:
    """Record a PENDING vendor invoice against a submitted purchase order."""
    created = await invoice.create_invoice(
        database,
        po_id=body.po_id,
        invoice_number=body.invoice_number,
        amount_cents=to_cents(body.amount),
        vendor_id=body.vendor_id,
    )
    return InvoiceResponse.from_service(created)


@router.get("/{invoice_id}", response_model=InvoiceResponse, operation_id="get_invoice")
async def get_invoice(
    invoice_id: int = InvoiceId,
    database: aiosqlite.Connection = Depends(get_database),
) -> InvoiceResponse:
    return InvoiceResponse.from_service(await invoice.fetch_invoice(database, invoice_id))


@router.post("/{invoice_id}/match", response_model=MatchResponse, operation_id="match_invoice")
async def match_invoice(
    invoice_id: int = InvoiceId,
    database: aiosqlite.Connection = Depends(get_database),
) -> MatchResponse:
    """3-way match: the invoice may not exceed received value not already matched.

    On failure (422 `amount_exceeds_received_value`), `details.suggested_action`
    tells the caller whether to wait for more goods or request a corrected invoice.
    """
    return MatchResponse.from_service(await invoice.match_invoice(database, invoice_id))


@router.post(
    "/{invoice_id}/approve",
    response_model=ApprovalResponse,
    operation_id="approve_invoice",
)
async def approve_invoice(
    invoice_id: int = InvoiceId,
    database: aiosqlite.Connection = Depends(get_database),
) -> ApprovalResponse:
    """Approve a MATCHED invoice and post balanced GL entries."""
    return ApprovalResponse.from_service(await ledger.approve_invoice(database, invoice_id))
