import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.db.database import connect_database
from app.db.migrations import initialize_database
from app.main import create_app
from service import invoice as invoice_service
from service import purchase_order as po_service
from service.errors import BusinessRuleError
from service.models import NewLineItem, ReceiptLineInput

ACME = 1
LEGACY_VENDOR = 3


class P2PApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        data_dir = Path(self.temp_dir.name)
        settings = Settings(
            data_dir=data_dir,
            sqlite_path=data_dir / "p2p.db",
            chroma_path=data_dir / "chroma",
            redis_url="redis://unused:6379/0",
        )
        asyncio.run(initialize_database(settings.sqlite_path))
        # The lifespan (Redis/Chroma) is not needed for these routes, so it is not started.
        self.client = TestClient(create_app(settings))

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def create_po(self, *lines: dict[str, Any], vendor_id: int = ACME) -> dict[str, Any]:
        response = self.client.post(
            "/purchase-orders",
            json={"vendor_id": vendor_id, "line_items": list(lines)},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def submitted_po(self) -> dict[str, Any]:
        po = self.create_po(
            {"sku": "SKU-9234", "qty_ordered": 50, "unit_cost": "12.50"},
            {"sku": "sku-1001", "qty_ordered": 10, "unit_cost": 4},
        )
        response = self.client.post(f"/purchase-orders/{po['id']}/submit")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def receive(self, po: dict[str, Any], *quantities: int) -> Any:
        lines = [
            {"line_item_id": line["id"], "quantity": qty}
            for line, qty in zip(po["line_items"], quantities, strict=False)
            if qty
        ]
        return self.client.post(
            f"/purchase-orders/{po['id']}/receive",
            json={"received_by": "dock-1", "line_items": lines},
        )

    def create_invoice(self, po_id: int, number: str, amount: str) -> dict[str, Any]:
        response = self.client.post(
            "/invoices",
            json={"po_id": po_id, "invoice_number": number, "amount": amount},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def assert_error(self, response: Any, status: int, code: str) -> dict[str, Any]:
        self.assertEqual(response.status_code, status, response.text)
        error = response.json()["error"]
        self.assertEqual(error["code"], code)
        return error["details"]

    def test_full_p2p_flow(self) -> None:
        po = self.submitted_po()
        self.assertEqual(po["status"], "SUBMITTED")
        self.assertEqual(po["ordered_value"], "665.00")
        self.assertEqual(po["line_items"][1]["sku"], "SKU-1001")

        partial = self.receive(po, 20)
        self.assertEqual(partial.status_code, 201, partial.text)
        partial_po = partial.json()
        self.assertEqual(partial_po["status"], "SUBMITTED")
        self.assertEqual(partial_po["line_items"][0]["receipt_status"], "PARTIAL")
        self.assertEqual(partial_po["line_items"][0]["qty_remaining"], 30)
        self.assertEqual(partial_po["line_items"][1]["receipt_status"], "NOT_RECEIVED")
        self.assertEqual(partial_po["received_value"], "250.00")

        complete = self.receive(po, 30, 10).json()
        self.assertEqual(complete["status"], "RECEIVED")
        self.assertTrue(complete["fully_received"])
        self.assertEqual(len(complete["receipts"]), 2)
        self.assertEqual(self.client.get(f"/purchase-orders/{po['id']}").json(), complete)

        invoice = self.create_invoice(po["id"], "INV-1", "665.00")
        self.assertEqual(invoice["status"], "PENDING")
        self.assertEqual(invoice["vendor_id"], ACME)

        matched = self.client.post(f"/invoices/{invoice['id']}/match")
        self.assertEqual(matched.status_code, 200, matched.text)
        self.assertEqual(matched.json()["invoice"]["status"], "MATCHED")
        self.assertFalse(matched.json()["match"]["partial_receipt_pending"])

        approved = self.client.post(f"/invoices/{invoice['id']}/approve")
        self.assertEqual(approved.status_code, 200, approved.text)
        body = approved.json()
        self.assertEqual(body["invoice"]["status"], "APPROVED")
        self.assertEqual(body["total_debit"], body["total_credit"])
        self.assertEqual(
            [(e["account_code"], e["debit"], e["credit"]) for e in body["gl_entries"]],
            [("AP-CONTROL", "665.00", "0.00"), ("EXP-MATERIALS", "0.00", "665.00")],
        )

        again = self.client.post(f"/invoices/{invoice['id']}/approve")
        details = self.assert_error(again, 409, "invoice_not_matched")
        self.assertEqual(details["current_status"], "APPROVED")

    def test_inactive_vendor_cannot_create_po(self) -> None:
        response = self.client.post(
            "/purchase-orders",
            json={
                "vendor_id": LEGACY_VENDOR,
                "line_items": [{"sku": "SKU-9234", "qty_ordered": 1, "unit_cost": "1.00"}],
            },
        )
        self.assert_error(response, 422, "vendor_inactive")

    def test_po_creation_validation(self) -> None:
        cases = [
            ({"vendor_id": 99, "line_items": [{"sku": "SKU-9234", "qty_ordered": 1, "unit_cost": 1}]}, "vendor_not_found"),
            ({"vendor_id": ACME, "line_items": [{"sku": "NOPE", "qty_ordered": 1, "unit_cost": 1}]}, "unknown_sku"),
            (
                {
                    "vendor_id": ACME,
                    "line_items": [
                        {"sku": "SKU-9234", "qty_ordered": 1, "unit_cost": 1},
                        {"sku": "sku-9234", "qty_ordered": 1, "unit_cost": 1},
                    ],
                },
                "duplicate_sku",
            ),
            ({"vendor_id": ACME, "line_items": [{"sku": "SKU-9234", "qty_ordered": 1, "unit_cost": "1.001"}]}, "validation_error"),
            ({"vendor_id": ACME, "line_items": [{"sku": "SKU-9234", "qty_ordered": 0, "unit_cost": 1}]}, "validation_error"),
            ({"vendor_id": ACME, "line_items": []}, "validation_error"),
            ({"vendor_id": ACME, "line_items": [{"sku": "SKU-9234", "qty_ordered": 1, "unit_cost": 1}], "extra": 1}, "validation_error"),
        ]
        for payload, code in cases:
            with self.subTest(code=code, payload=payload):
                self.assert_error(self.client.post("/purchase-orders", json=payload), 422, code)

    def test_status_transitions(self) -> None:
        po = self.create_po({"sku": "SKU-9234", "qty_ordered": 5, "unit_cost": "2.00"})
        self.assert_error(self.receive(po, 1), 409, "invalid_po_status")
        self.assert_error(
            self.client.post("/invoices", json={"po_id": po["id"], "invoice_number": "X", "amount": 1}),
            409,
            "invalid_po_status",
        )
        self.client.post(f"/purchase-orders/{po['id']}/submit")
        self.assert_error(self.client.post(f"/purchase-orders/{po['id']}/submit"), 409, "invalid_po_status")
        self.assert_error(self.client.get("/purchase-orders/999"), 404, "purchase_order_not_found")
        self.assert_error(self.client.post("/invoices/999/match"), 404, "invoice_not_found")

    def test_cannot_receive_more_than_ordered(self) -> None:
        po = self.submitted_po()
        details = self.assert_error(self.receive(po, 51), 422, "over_receipt")
        self.assertEqual(details["lines"][0]["qty_remaining"], 50)

        self.receive(po, 45)
        details = self.assert_error(self.receive(po, 6), 422, "over_receipt")
        self.assertEqual(details["lines"][0]["qty_remaining"], 5)
        unchanged = self.client.get(f"/purchase-orders/{po['id']}").json()
        self.assertEqual(unchanged["line_items"][0]["qty_received"], 45)
        self.assertEqual(len(unchanged["receipts"]), 1)

        other = self.submitted_po()
        foreign_line = {"line_item_id": other["line_items"][0]["id"], "quantity": 1}
        response = self.client.post(
            f"/purchase-orders/{po['id']}/receive",
            json={"received_by": "dock-1", "line_items": [foreign_line]},
        )
        self.assert_error(response, 422, "line_item_not_found")

    def test_match_rejects_amount_above_received_value(self) -> None:
        po = self.submitted_po()
        self.receive(po, 20)
        invoice = self.create_invoice(po["id"], "INV-OVER", "250.01")

        details = self.assert_error(
            self.client.post(f"/invoices/{invoice['id']}/match"),
            422,
            "amount_exceeds_received_value",
        )
        self.assertEqual(details["available_cents"], 25000)
        self.assertEqual(details["shortfall_cents"], 1)
        self.assertTrue(details["partial_receipt_pending"])
        self.assertEqual(details["suggested_action"], "await_goods_receipt")
        self.assertEqual(self.client.get(f"/invoices/{invoice['id']}").json()["status"], "PENDING")

        self.receive(po, 30, 10)
        matched = self.client.post(f"/invoices/{invoice['id']}/match")
        self.assertEqual(matched.status_code, 200, matched.text)

    def test_partial_receipt_is_flagged_on_successful_match(self) -> None:
        po = self.submitted_po()
        self.receive(po, 20)
        invoice = self.create_invoice(po["id"], "INV-PART", "250.00")
        response = self.client.post(f"/invoices/{invoice['id']}/match")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["match"]["partial_receipt_pending"])

    def test_multiple_invoices_cannot_claim_the_same_received_value(self) -> None:
        po = self.submitted_po()
        self.receive(po, 50, 10)
        first = self.create_invoice(po["id"], "INV-A", "600.00")
        second = self.create_invoice(po["id"], "INV-B", "100.00")
        self.assertEqual(self.client.post(f"/invoices/{first['id']}/match").status_code, 200)

        details = self.assert_error(
            self.client.post(f"/invoices/{second['id']}/match"),
            422,
            "amount_exceeds_received_value",
        )
        self.assertEqual(details["previously_matched_cents"], 60000)
        self.assertEqual(details["available_cents"], 6500)
        self.assertEqual(details["suggested_action"], "request_corrected_invoice")

    def test_invoice_validation(self) -> None:
        po = self.submitted_po()
        self.create_invoice(po["id"], "INV-DUP", "1.00")
        self.assert_error(
            self.client.post("/invoices", json={"po_id": po["id"], "invoice_number": "INV-DUP", "amount": 1}),
            409,
            "duplicate_invoice_number",
        )
        self.assert_error(
            self.client.post(
                "/invoices",
                json={"po_id": po["id"], "invoice_number": "INV-V", "amount": 1, "vendor_id": 2},
            ),
            422,
            "vendor_mismatch",
        )
        self.assert_error(
            self.client.post("/invoices", json={"po_id": 999, "invoice_number": "INV-X", "amount": 1}),
            422,
            "purchase_order_not_found",
        )

    def test_cannot_approve_unmatched_invoice(self) -> None:
        po = self.submitted_po()
        invoice = self.create_invoice(po["id"], "INV-U", "1.00")
        details = self.assert_error(
            self.client.post(f"/invoices/{invoice['id']}/approve"),
            409,
            "invoice_not_matched",
        )
        self.assertEqual(details["suggested_action"], "match_invoice")


class ConcurrentMatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_matches_do_not_over_claim(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "p2p.db"
            await initialize_database(path)
            async with connect_database(path) as database:
                po = await po_service.create_purchase_order(
                    database, ACME, [NewLineItem("SKU-9234", 10, 1000)]
                )
                await po_service.submit_purchase_order(database, po.id)
                await po_service.receive_goods(
                    database, po.id, "dock", [ReceiptLineInput(po.line_items[0].id, 10)]
                )
                invoice_ids = [
                    (await invoice_service.create_invoice(database, po.id, f"INV-{n}", 7000)).id
                    for n in range(2)
                ]

            async def match(invoice_id: int) -> bool:
                async with connect_database(path) as database:
                    try:
                        await invoice_service.match_invoice(database, invoice_id)
                    except BusinessRuleError:
                        return False
                    return True

            results = await asyncio.gather(*(match(invoice_id) for invoice_id in invoice_ids))
            self.assertEqual(sorted(results), [False, True])


if __name__ == "__main__":
    unittest.main()
