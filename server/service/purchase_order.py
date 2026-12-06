"""Purchase order lifecycle: create, submit, receive, and read."""

from collections.abc import Sequence

import aiosqlite

from service.db import transaction
from service.errors import BusinessRuleError, ConflictError, NotFoundError
from service.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    LineItem,
    NewLineItem,
    PurchaseOrder,
    ReceiptLineInput,
)


async def get_purchase_order(database: aiosqlite.Connection, po_id: int) -> PurchaseOrder:
    async with database.execute(
        "SELECT po.id, po.vendor_id, v.name AS vendor_name, po.status, po.created_at "
        "FROM purchase_orders po JOIN vendors v ON v.id = po.vendor_id WHERE po.id = ?",
        (po_id,),
    ) as cursor:
        po = await cursor.fetchone()
    if po is None:
        raise NotFoundError(
            f"Purchase order {po_id} was not found.",
            code="purchase_order_not_found",
            details={"po_id": po_id},
        )

    async with database.execute(
        "SELECT id, sku, description, qty_ordered, qty_received, unit_cost_cents "
        "FROM po_line_items WHERE po_id = ? ORDER BY id",
        (po_id,),
    ) as cursor:
        lines = tuple(LineItem(**dict(row)) for row in await cursor.fetchall())

    async with database.execute(
        "SELECT r.id, r.received_by, r.received_at, rl.po_line_item_id, rl.quantity "
        "FROM goods_receipts r JOIN goods_receipt_lines rl ON rl.receipt_id = r.id "
        "WHERE r.po_id = ? ORDER BY r.id, rl.id",
        (po_id,),
    ) as cursor:
        receipt_rows = await cursor.fetchall()

    receipts: dict[int, tuple[str, str, list[GoodsReceiptLine]]] = {}
    for row in receipt_rows:
        entry = receipts.setdefault(row["id"], (row["received_by"], row["received_at"], []))
        entry[2].append(GoodsReceiptLine(row["po_line_item_id"], row["quantity"]))

    return PurchaseOrder(
        id=po["id"],
        vendor_id=po["vendor_id"],
        vendor_name=po["vendor_name"],
        status=po["status"],
        created_at=po["created_at"],
        line_items=lines,
        receipts=tuple(
            GoodsReceipt(receipt_id, received_by, received_at, tuple(receipt_lines))
            for receipt_id, (received_by, received_at, receipt_lines) in receipts.items()
        ),
    )


async def create_purchase_order(
    database: aiosqlite.Connection,
    vendor_id: int,
    line_items: Sequence[NewLineItem],
) -> PurchaseOrder:
    if not line_items:
        raise BusinessRuleError(
            "A purchase order needs at least one line item.",
            code="empty_purchase_order",
        )
    requested = [line.sku.strip().upper() for line in line_items]
    duplicates = sorted({sku for sku in requested if requested.count(sku) > 1})
    if duplicates:
        raise BusinessRuleError(
            "Each SKU may appear only once per purchase order; combine the quantities.",
            code="duplicate_sku",
            details={"skus": duplicates},
        )

    async with transaction(database):
        async with database.execute(
            "SELECT id, name, is_active FROM vendors WHERE id = ?",
            (vendor_id,),
        ) as cursor:
            vendor = await cursor.fetchone()
        if vendor is None:
            raise BusinessRuleError(
                f"Vendor {vendor_id} does not exist.",
                code="vendor_not_found",
                details={"vendor_id": vendor_id},
            )
        if not vendor["is_active"]:
            raise BusinessRuleError(
                f"Vendor {vendor['name']} is inactive and cannot receive new purchase orders.",
                code="vendor_inactive",
                details={"vendor_id": vendor_id, "vendor_name": vendor["name"]},
            )

        placeholders = ", ".join("?" for _ in requested)
        async with database.execute(
            f"SELECT sku, description FROM skus WHERE sku IN ({placeholders})",
            requested,
        ) as cursor:
            catalog = {row["sku"].upper(): row for row in await cursor.fetchall()}
        unknown = [sku for sku in requested if sku not in catalog]
        if unknown:
            raise BusinessRuleError(
                "One or more SKUs are not in the catalog.",
                code="unknown_sku",
                details={"skus": unknown},
            )

        cursor = await database.execute(
            "INSERT INTO purchase_orders (vendor_id) VALUES (?)",
            (vendor_id,),
        )
        po_id = cursor.lastrowid
        await database.executemany(
            "INSERT INTO po_line_items (po_id, sku, description, qty_ordered, unit_cost_cents) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (
                    po_id,
                    catalog[sku]["sku"],
                    line.description or catalog[sku]["description"],
                    line.qty_ordered,
                    line.unit_cost_cents,
                )
                for sku, line in zip(requested, line_items, strict=True)
            ],
        )

    assert po_id is not None
    return await get_purchase_order(database, po_id)


async def _locked_status(database: aiosqlite.Connection, po_id: int) -> str:
    async with database.execute(
        "SELECT status FROM purchase_orders WHERE id = ?",
        (po_id,),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        raise NotFoundError(
            f"Purchase order {po_id} was not found.",
            code="purchase_order_not_found",
            details={"po_id": po_id},
        )
    return row["status"]


async def submit_purchase_order(database: aiosqlite.Connection, po_id: int) -> PurchaseOrder:
    async with transaction(database):
        status = await _locked_status(database, po_id)
        if status != "DRAFT":
            raise ConflictError(
                f"Only DRAFT purchase orders can be submitted; this one is {status}.",
                code="invalid_po_status",
                details={"po_id": po_id, "current_status": status, "allowed_statuses": ["DRAFT"]},
            )
        await database.execute(
            "UPDATE purchase_orders SET status = 'SUBMITTED' WHERE id = ?",
            (po_id,),
        )
    return await get_purchase_order(database, po_id)


async def receive_goods(
    database: aiosqlite.Connection,
    po_id: int,
    received_by: str,
    line_items: Sequence[ReceiptLineInput],
) -> PurchaseOrder:
    if not line_items:
        raise BusinessRuleError(
            "A goods receipt needs at least one line item.",
            code="empty_goods_receipt",
        )
    ids = [line.line_item_id for line in line_items]
    duplicates = sorted({line_id for line_id in ids if ids.count(line_id) > 1})
    if duplicates:
        raise BusinessRuleError(
            "Each PO line may appear only once per goods receipt; combine the quantities.",
            code="duplicate_line_item",
            details={"line_item_ids": duplicates},
        )

    async with transaction(database):
        status = await _locked_status(database, po_id)
        if status != "SUBMITTED":
            raise ConflictError(
                f"Goods can only be received against SUBMITTED purchase orders; this one is {status}.",
                code="invalid_po_status",
                details={"po_id": po_id, "current_status": status, "allowed_statuses": ["SUBMITTED"]},
            )

        async with database.execute(
            "SELECT id, qty_ordered, qty_received FROM po_line_items WHERE po_id = ?",
            (po_id,),
        ) as cursor:
            po_lines = {row["id"]: row for row in await cursor.fetchall()}

        unknown = [line_id for line_id in ids if line_id not in po_lines]
        if unknown:
            raise BusinessRuleError(
                f"One or more line items do not belong to purchase order {po_id}.",
                code="line_item_not_found",
                details={"po_id": po_id, "line_item_ids": unknown},
            )

        over_received = [
            {
                "line_item_id": line.line_item_id,
                "qty_ordered": po_lines[line.line_item_id]["qty_ordered"],
                "qty_received": po_lines[line.line_item_id]["qty_received"],
                "qty_remaining": po_lines[line.line_item_id]["qty_ordered"]
                - po_lines[line.line_item_id]["qty_received"],
                "qty_requested": line.quantity,
            }
            for line in line_items
            if po_lines[line.line_item_id]["qty_received"] + line.quantity
            > po_lines[line.line_item_id]["qty_ordered"]
        ]
        if over_received:
            raise BusinessRuleError(
                "Cannot receive more than the quantity ordered.",
                code="over_receipt",
                details={"po_id": po_id, "lines": over_received},
            )

        cursor = await database.execute(
            "INSERT INTO goods_receipts (po_id, received_by) VALUES (?, ?)",
            (po_id, received_by.strip()),
        )
        receipt_id = cursor.lastrowid
        await database.executemany(
            "INSERT INTO goods_receipt_lines (receipt_id, po_id, po_line_item_id, quantity) "
            "VALUES (?, ?, ?, ?)",
            [(receipt_id, po_id, line.line_item_id, line.quantity) for line in line_items],
        )
        await database.executemany(
            "UPDATE po_line_items SET qty_received = qty_received + ? WHERE id = ?",
            [(line.quantity, line.line_item_id) for line in line_items],
        )
        await database.execute(
            "UPDATE purchase_orders SET status = 'RECEIVED' WHERE id = ? AND NOT EXISTS ("
            "SELECT 1 FROM po_line_items WHERE po_id = ? AND qty_received < qty_ordered)",
            (po_id, po_id),
        )

    return await get_purchase_order(database, po_id)
