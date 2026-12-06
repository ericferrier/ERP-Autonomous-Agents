import aiosqlite
from fastapi import APIRouter, Depends, Path, status

from app.api.dependencies import get_database
from app.api.responses import ERROR_RESPONSES
from app.schemas.purchase_orders import (
    GoodsReceiptCreate,
    PurchaseOrderCreate,
    PurchaseOrderResponse,
)
from service import purchase_order

router = APIRouter(prefix="/purchase-orders", tags=["purchase-orders"], responses=ERROR_RESPONSES)

PoId = Path(gt=0, description="Purchase order id")


@router.post(
    "",
    response_model=PurchaseOrderResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_purchase_order",
)
async def create_purchase_order(
    body: PurchaseOrderCreate,
    database: aiosqlite.Connection = Depends(get_database),
) -> PurchaseOrderResponse:
    """Create a DRAFT purchase order for an active vendor."""
    po = await purchase_order.create_purchase_order(
        database,
        body.vendor_id,
        [line.to_service() for line in body.line_items],
    )
    return PurchaseOrderResponse.from_service(po)


@router.get("/{po_id}", response_model=PurchaseOrderResponse, operation_id="get_purchase_order")
async def get_purchase_order(
    po_id: int = PoId,
    database: aiosqlite.Connection = Depends(get_database),
) -> PurchaseOrderResponse:
    """Return the PO with per-line receipt status and all goods receipts."""
    return PurchaseOrderResponse.from_service(
        await purchase_order.get_purchase_order(database, po_id)
    )


@router.post(
    "/{po_id}/submit",
    response_model=PurchaseOrderResponse,
    operation_id="submit_purchase_order",
)
async def submit_purchase_order(
    po_id: int = PoId,
    database: aiosqlite.Connection = Depends(get_database),
) -> PurchaseOrderResponse:
    """Move a DRAFT purchase order to SUBMITTED."""
    return PurchaseOrderResponse.from_service(
        await purchase_order.submit_purchase_order(database, po_id)
    )


@router.post(
    "/{po_id}/receive",
    response_model=PurchaseOrderResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="receive_goods",
)
async def receive_goods(
    body: GoodsReceiptCreate,
    po_id: int = PoId,
    database: aiosqlite.Connection = Depends(get_database),
) -> PurchaseOrderResponse:
    """Record a full or partial goods receipt; the PO becomes RECEIVED when every line is complete."""
    po = await purchase_order.receive_goods(
        database,
        po_id,
        body.received_by,
        [line.to_service() for line in body.line_items],
    )
    return PurchaseOrderResponse.from_service(po)
