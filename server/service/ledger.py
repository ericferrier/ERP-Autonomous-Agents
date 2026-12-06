"""Invoice approval and GL posting."""

import aiosqlite

from service.db import transaction, utc_timestamp
from service.errors import ConflictError
from service.invoice import fetch_invoice
from service.models import Approval, GLEntry

AP_CONTROL_ACCOUNT = "AP-CONTROL"


async def approve_invoice(database: aiosqlite.Connection, invoice_id: int) -> Approval:
    """Approve a MATCHED invoice and post a balanced pair of GL entries.

    Per the challenge specification, AP Control is debited and the vendor's
    expense account is credited (see TODO.md: GL entry direction).
    """
    async with transaction(database):
        invoice = await fetch_invoice(database, invoice_id)
        if invoice.status != "MATCHED":
            raise ConflictError(
                f"Only MATCHED invoices can be approved; this one is {invoice.status}.",
                code="invoice_not_matched",
                details={
                    "invoice_id": invoice_id,
                    "current_status": invoice.status,
                    "allowed_statuses": ["MATCHED"],
                    "suggested_action": (
                        "match_invoice" if invoice.status == "PENDING" else "none_already_approved"
                    ),
                },
            )

        async with database.execute(
            "SELECT expense_account FROM vendors WHERE id = ?",
            (invoice.vendor_id,),
        ) as cursor:
            vendor = await cursor.fetchone()
        assert vendor is not None

        posted_at = utc_timestamp()
        postings = (
            (AP_CONTROL_ACCOUNT, invoice.amount_cents, 0),
            (vendor["expense_account"], 0, invoice.amount_cents),
        )
        if sum(debit for _, debit, _ in postings) != sum(credit for _, _, credit in postings):
            raise RuntimeError("GL postings are unbalanced")

        await database.executemany(
            "INSERT INTO gl_entries (invoice_id, account_code, debit_cents, credit_cents, posted_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(invoice_id, account, debit, credit, posted_at) for account, debit, credit in postings],
        )
        await database.execute(
            "UPDATE invoices SET status = 'APPROVED' WHERE id = ?",
            (invoice_id,),
        )

    async with database.execute(
        "SELECT id, invoice_id, account_code, debit_cents, credit_cents, posted_at "
        "FROM gl_entries WHERE invoice_id = ? ORDER BY id",
        (invoice_id,),
    ) as cursor:
        entries = tuple(GLEntry(**dict(row)) for row in await cursor.fetchall())

    return Approval(invoice=await fetch_invoice(database, invoice_id), gl_entries=entries)
