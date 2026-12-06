"""Invoice creation and 3-way matching against the PO and goods receipts."""

import aiosqlite

from service.db import transaction
from service.errors import BusinessRuleError, ConflictError, NotFoundError
from service.models import Invoice, MatchResult

# Invoice statuses that hold a claim on the PO's received value.
RESERVING_STATUSES = ("MATCHED", "APPROVED", "PAID")


async def fetch_invoice(database: aiosqlite.Connection, invoice_id: int) -> Invoice:
    async with database.execute(
        "SELECT id, vendor_id, po_id, invoice_number, amount_cents, status "
        "FROM invoices WHERE id = ?",
        (invoice_id,),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        raise NotFoundError(
            f"Invoice {invoice_id} was not found.",
            code="invoice_not_found",
            details={"invoice_id": invoice_id},
        )
    return Invoice(**dict(row))


async def create_invoice(
    database: aiosqlite.Connection,
    po_id: int,
    invoice_number: str,
    amount_cents: int,
    vendor_id: int | None = None,
) -> Invoice:
    invoice_number = invoice_number.strip()
    async with transaction(database):
        async with database.execute(
            "SELECT vendor_id, status FROM purchase_orders WHERE id = ?",
            (po_id,),
        ) as cursor:
            po = await cursor.fetchone()
        if po is None:
            raise BusinessRuleError(
                f"Purchase order {po_id} does not exist.",
                code="purchase_order_not_found",
                details={"po_id": po_id},
            )
        if vendor_id is not None and vendor_id != po["vendor_id"]:
            raise BusinessRuleError(
                "The invoice vendor does not match the purchase order vendor.",
                code="vendor_mismatch",
                details={"vendor_id": vendor_id, "po_vendor_id": po["vendor_id"]},
            )
        if po["status"] == "DRAFT":
            raise ConflictError(
                "Invoices cannot be recorded against a DRAFT purchase order; submit it first.",
                code="invalid_po_status",
                details={
                    "po_id": po_id,
                    "current_status": po["status"],
                    "allowed_statuses": ["SUBMITTED", "RECEIVED", "CLOSED"],
                },
            )

        async with database.execute(
            "SELECT id FROM invoices WHERE vendor_id = ? AND invoice_number = ?",
            (po["vendor_id"], invoice_number),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing is not None:
            raise ConflictError(
                f"Invoice number {invoice_number} already exists for this vendor.",
                code="duplicate_invoice_number",
                details={"existing_invoice_id": existing["id"], "invoice_number": invoice_number},
            )

        cursor = await database.execute(
            "INSERT INTO invoices (vendor_id, po_id, invoice_number, amount_cents) "
            "VALUES (?, ?, ?, ?)",
            (po["vendor_id"], po_id, invoice_number, amount_cents),
        )
        invoice_id = cursor.lastrowid

    assert invoice_id is not None
    return await fetch_invoice(database, invoice_id)


async def match_invoice(database: aiosqlite.Connection, invoice_id: int) -> MatchResult:
    """Match an invoice against goods actually received on its PO.

    Matched value is reserved: the invoice may only claim received value not
    already claimed by other MATCHED, APPROVED, or PAID invoices on the PO.
    """
    async with transaction(database):
        invoice = await fetch_invoice(database, invoice_id)
        if invoice.status != "PENDING":
            raise ConflictError(
                f"Only PENDING invoices can be matched; this one is {invoice.status}.",
                code="invalid_invoice_status",
                details={
                    "invoice_id": invoice_id,
                    "current_status": invoice.status,
                    "allowed_statuses": ["PENDING"],
                },
            )

        async with database.execute(
            "SELECT COALESCE(SUM(qty_received * unit_cost_cents), 0) AS received_value, "
            "COALESCE(SUM(qty_received < qty_ordered), 0) AS pending_lines "
            "FROM po_line_items WHERE po_id = ?",
            (invoice.po_id,),
        ) as cursor:
            receipt = await cursor.fetchone()
        placeholders = ", ".join("?" for _ in RESERVING_STATUSES)
        async with database.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS matched FROM invoices "
            f"WHERE po_id = ? AND id != ? AND status IN ({placeholders})",
            (invoice.po_id, invoice_id, *RESERVING_STATUSES),
        ) as cursor:
            reserved = await cursor.fetchone()
        assert receipt is not None and reserved is not None

        result = MatchResult(
            invoice=invoice,
            received_value_cents=receipt["received_value"],
            previously_matched_cents=reserved["matched"],
            partial_receipt_pending=receipt["pending_lines"] > 0,
        )
        if invoice.amount_cents > result.available_before_match_cents:
            raise BusinessRuleError(
                "Invoice amount exceeds the value of goods received and not yet matched.",
                code="amount_exceeds_received_value",
                details={
                    "invoice_id": invoice_id,
                    "po_id": invoice.po_id,
                    "invoice_amount_cents": invoice.amount_cents,
                    "received_value_cents": result.received_value_cents,
                    "previously_matched_cents": result.previously_matched_cents,
                    "available_cents": result.available_before_match_cents,
                    "shortfall_cents": invoice.amount_cents
                    - result.available_before_match_cents,
                    "partial_receipt_pending": result.partial_receipt_pending,
                    "retryable": result.partial_receipt_pending,
                    "suggested_action": (
                        "await_goods_receipt"
                        if result.partial_receipt_pending
                        else "request_corrected_invoice"
                    ),
                },
            )

        await database.execute(
            "UPDATE invoices SET status = 'MATCHED' WHERE id = ?",
            (invoice_id,),
        )

    return MatchResult(
        invoice=await fetch_invoice(database, invoice_id),
        received_value_cents=result.received_value_cents,
        previously_matched_cents=result.previously_matched_cents,
        partial_receipt_pending=result.partial_receipt_pending,
    )
