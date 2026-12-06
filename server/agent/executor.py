"""Executor agent: runs an approved plan through the P2P services.

Each step is its own transaction in the service layer, so steps completed
before a failure stay committed and are reported to the Error agent.
"""

from pathlib import Path
from typing import Any

import aiosqlite

from agent.plan import (
    STEP_ADAPTER,
    ApproveInvoiceStep,
    CreateInvoiceStep,
    CreatePurchaseOrderStep,
    MatchInvoiceStep,
    ReceiveGoodsStep,
    SubmitPurchaseOrderStep,
)
from app.db.database import connect_database
from app.schemas.common import ErrorDetail
from app.schemas.invoices import ApprovalResponse, InvoiceResponse, MatchResponse
from app.schemas.money import to_cents
from app.schemas.purchase_orders import PurchaseOrderResponse
from service import invoice, ledger, purchase_order
from service.errors import BusinessRuleError, ServiceError
from service.models import NewLineItem, ReceiptLineInput
from service.vendor import find_vendor_by_name


def _resolve(value: int | str, kind: str, created: dict[int, dict[str, int]]) -> int:
    if isinstance(value, int):
        return value
    # Plan validation guarantees the referenced step ran earlier and created this kind.
    return created[int(value.split(":")[1])][kind]


async def _receive_lines(
    database: aiosqlite.Connection,
    po_id: int,
    step: ReceiveGoodsStep,
) -> list[ReceiptLineInput]:
    po = await purchase_order.get_purchase_order(database, po_id)
    if step.line_items is None:
        lines = [ReceiptLineInput(line.id, line.qty_remaining) for line in po.line_items if line.qty_remaining]
        if not lines:
            raise BusinessRuleError(
                f"Purchase order {po_id} has nothing left to receive.",
                code="nothing_to_receive",
                details={"po_id": po_id},
            )
        return lines

    by_sku = {line.sku.upper(): line for line in po.line_items}
    missing = [line.sku for line in step.line_items if line.sku.upper() not in by_sku]
    if missing:
        raise BusinessRuleError(
            f"One or more SKUs are not on purchase order {po_id}.",
            code="sku_not_on_purchase_order",
            details={"po_id": po_id, "skus": missing},
        )
    return [ReceiptLineInput(by_sku[line.sku.upper()].id, line.quantity) for line in step.line_items]


async def _run_step(
    database: aiosqlite.Connection,
    step: Any,
    created: dict[int, dict[str, int]],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Run one step; returns the API-shaped result and any record it created."""
    match step:
        case CreatePurchaseOrderStep():
            vendor = await find_vendor_by_name(database, step.vendor_name)
            po = await purchase_order.create_purchase_order(
                database,
                vendor.id,
                [NewLineItem(line.sku, line.quantity, to_cents(line.unit_cost)) for line in step.line_items],
            )
            return PurchaseOrderResponse.from_service(po).model_dump(mode="json"), {"purchase_order": po.id}
        case SubmitPurchaseOrderStep():
            po = await purchase_order.submit_purchase_order(
                database, _resolve(step.purchase_order, "purchase_order", created)
            )
            return PurchaseOrderResponse.from_service(po).model_dump(mode="json"), {}
        case ReceiveGoodsStep():
            po_id = _resolve(step.purchase_order, "purchase_order", created)
            lines = await _receive_lines(database, po_id, step)
            po = await purchase_order.receive_goods(database, po_id, step.received_by, lines)
            return PurchaseOrderResponse.from_service(po).model_dump(mode="json"), {}
        case CreateInvoiceStep():
            created_invoice = await invoice.create_invoice(
                database,
                po_id=_resolve(step.purchase_order, "purchase_order", created),
                invoice_number=step.invoice_number,
                amount_cents=to_cents(step.amount),
            )
            return InvoiceResponse.from_service(created_invoice).model_dump(mode="json"), {
                "invoice": created_invoice.id
            }
        case MatchInvoiceStep():
            result = await invoice.match_invoice(database, _resolve(step.invoice, "invoice", created))
            return MatchResponse.from_service(result).model_dump(mode="json"), {}
        case ApproveInvoiceStep():
            approval = await ledger.approve_invoice(database, _resolve(step.invoice, "invoice", created))
            return ApprovalResponse.from_service(approval).model_dump(mode="json"), {}
    raise TypeError(f"Unsupported plan step {type(step).__name__}")


async def execute_plan(
    sqlite_path: Path,
    plan: dict[str, Any],
    round_number: int,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Run steps in order and stop at the first business failure.

    Returns the execution records and the failure envelope (None on success).
    Unexpected exceptions propagate so they are not mistaken for business errors.
    """
    records: list[dict[str, Any]] = []
    created: dict[int, dict[str, int]] = {}
    async with connect_database(sqlite_path) as database:
        for planned in plan["steps"]:
            step = STEP_ADAPTER.validate_python(planned["parameters"])
            record = {
                "round": round_number,
                "step": planned["number"],
                "action": planned["action"],
                "description": planned["description"],
            }
            try:
                result, new_records = await _run_step(database, step, created)
            except ServiceError as error:
                failure = ErrorDetail(code=error.code, message=error.message, details=error.details)
                records.append({**record, "status": "failed", "result": None, "error": failure.model_dump()})
                return records, {**failure.model_dump(), "step": planned["number"], "action": planned["action"]}
            created[planned["number"]] = new_records
            records.append(
                {**record, "status": "succeeded", "result": result, "error": None, "created": new_records}
            )
    return records, None
