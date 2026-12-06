import asyncio
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from agent.graph import AgentDependencies, build_agent_graph
from agent.plan import (
    CreateInvoiceStep,
    CreatePurchaseOrderStep,
    MatchInvoiceStep,
    PlanDraft,
    PlannedLine,
    PlannedReceiptLine,
    ReceiveGoodsStep,
    RecoveryDraft,
    SubmitPurchaseOrderStep,
)
from agent.rules import parse_instruction
from agent.runner import AgentRunner
from app.config import Settings
from app.db.database import connect_database
from app.db.migrations import initialize_database
from app.main import create_app
from service.errors import ConflictError

INSTRUCTION = 'Create a PO for 50 units of SKU-9234 from vendor ACME at $12.50/unit"'


class FakePlanner:
    def __init__(self, draft: PlanDraft | None = None, error: Exception | None = None) -> None:
        self.draft = draft
        self.error = error
        self.calls: list[str] = []

    async def draft_plan(self, instruction: str, catalog: str) -> PlanDraft:
        self.calls.append(catalog)
        if self.error:
            raise self.error
        assert self.draft is not None
        return self.draft


class FakeRecovery:
    def __init__(self, build: Any) -> None:
        self.build = build
        self.contexts: list[dict[str, Any]] = []

    async def draft_recovery(self, context: dict[str, Any], catalog: str) -> RecoveryDraft:
        self.contexts.append(context)
        return self.build(context)


def p2p_draft() -> PlanDraft:
    return PlanDraft(
        summary="Order, partially receive, invoice and match",
        steps=[
            CreatePurchaseOrderStep(
                action="create_purchase_order",
                vendor_name="acme",
                line_items=[PlannedLine(sku="SKU-9234", quantity=50, unit_cost=Decimal("12.50"))],
            ),
            SubmitPurchaseOrderStep(action="submit_purchase_order", purchase_order="step:1"),
            ReceiveGoodsStep(
                action="receive_goods",
                purchase_order="step:1",
                line_items=[PlannedReceiptLine(sku="SKU-9234", quantity=20)],
            ),
            CreateInvoiceStep(
                action="create_invoice", purchase_order="step:1", invoice_number="INV-77", amount=Decimal("625.00")
            ),
            MatchInvoiceStep(action="match_invoice", invoice="step:4"),
        ],
    )


class RulesParserTests(unittest.TestCase):
    def test_parses_supported_commands(self) -> None:
        draft = parse_instruction(INSTRUCTION)
        assert draft is not None
        step = draft.steps[0]
        self.assertIsInstance(step, CreatePurchaseOrderStep)
        self.assertEqual((step.vendor_name, step.line_items[0].sku), ("ACME", "SKU-9234"))
        self.assertEqual((step.line_items[0].quantity, step.line_items[0].unit_cost), (50, Decimal("12.50")))

        submitted = parse_instruction("create purchase order for 3 sku-1001 from Northwind Supply at 4 each and submit it.")
        assert submitted is not None
        self.assertEqual([s.action for s in submitted.steps], ["create_purchase_order", "submit_purchase_order"])
        self.assertEqual(submitted.steps[1].purchase_order, "step:1")

        self.assertEqual(parse_instruction("Approve invoice #4").steps[0].invoice, 4)  # type: ignore[union-attr]
        self.assertEqual(parse_instruction("submit PO 9").steps[0].purchase_order, 9)  # type: ignore[union-attr]

    def test_rejects_unsupported_text(self) -> None:
        for text in ("Pay everyone", "Create a PO for lots of SKU-9234 from ACME", "approve invoice 4 and delete the ledger"):
            with self.subTest(text=text):
                self.assertIsNone(parse_instruction(text))


class AgentWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "p2p.db"
        await initialize_database(self.db_path)

    async def asyncTearDown(self) -> None:
        self.temp_dir.cleanup()

    def runner(self, **deps: Any) -> AgentRunner:
        return AgentRunner(build_agent_graph(AgentDependencies(sqlite_path=self.db_path, **deps), InMemorySaver()))

    async def scalar(self, sql: str) -> Any:
        async with connect_database(self.db_path) as database:
            async with database.execute(sql) as cursor:
                row = await cursor.fetchone()
        assert row is not None
        return row[0]

    async def test_rules_plan_waits_for_approval_then_executes(self) -> None:
        runner = self.runner()
        run = await runner.start(INSTRUCTION)
        self.assertEqual(run["status"], "awaiting_approval")
        self.assertTrue(run["awaiting_approval"])
        self.assertEqual(run["plan"]["source"], "rules")
        self.assertIn("No OpenAI API key", run["plan"]["notes"][0])
        self.assertEqual(await self.scalar("SELECT COUNT(*) FROM purchase_orders"), 0)

        done = await runner.decide(run["run_id"], approved=True, plan_version=1)
        self.assertEqual(done["status"], "completed")
        self.assertFalse(done["awaiting_approval"])
        result = done["executed"][0]["result"]
        self.assertEqual((result["vendor_name"], result["ordered_value"]), ("ACME", "625.00"))
        self.assertEqual(await self.scalar("SELECT unit_cost_cents FROM po_line_items"), 1250)

        with self.assertRaises(ConflictError) as raised:
            await runner.decide(run["run_id"], approved=True, plan_version=1)
        self.assertEqual(raised.exception.code, "run_not_awaiting_approval")
        self.assertEqual(await self.scalar("SELECT COUNT(*) FROM purchase_orders"), 1)

    async def test_rejection_and_version_mismatch_do_not_execute(self) -> None:
        runner = self.runner()
        run = await runner.start(INSTRUCTION)
        with self.assertRaises(ConflictError) as raised:
            await runner.decide(run["run_id"], approved=True, plan_version=2)
        self.assertEqual(raised.exception.code, "plan_version_mismatch")

        rejected = await runner.decide(run["run_id"], approved=False, plan_version=1)
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(await self.scalar("SELECT COUNT(*) FROM purchase_orders"), 0)

    async def test_concurrent_approvals_execute_once(self) -> None:
        runner = self.runner()
        run = await runner.start(INSTRUCTION)
        results = await asyncio.gather(
            runner.decide(run["run_id"], approved=True, plan_version=1),
            runner.decide(run["run_id"], approved=True, plan_version=1),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(result, ConflictError) for result in results), 1)
        self.assertEqual(await self.scalar("SELECT COUNT(*) FROM purchase_orders"), 1)

    async def test_invalid_plans_cannot_be_approved(self) -> None:
        runner = self.runner()
        for instruction, issue in (
            ("Create a PO for 5 units of SKU-9234 from vendor Legacy Vendor at $1/unit", "inactive"),
            ("Create a PO for 5 units of SKU-0000 from vendor ACME at $1/unit", "not in the catalog"),
            ("Please pay all my vendors", "rule-based parser supports only"),
        ):
            with self.subTest(instruction=instruction):
                run = await runner.start(instruction)
                self.assertEqual(run["status"], "invalid_plan")
                self.assertFalse(run["awaiting_approval"])
                self.assertIn(issue, run["plan"]["issues"][0])
                with self.assertRaises(ConflictError):
                    await runner.decide(run["run_id"], approved=True, plan_version=1)

    async def test_invalid_step_reference_is_reported(self) -> None:
        draft = PlanDraft(
            summary="bad",
            steps=[SubmitPurchaseOrderStep(action="submit_purchase_order", purchase_order="step:1")],
        )
        run = await self.runner(planner=FakePlanner(draft)).start("anything")
        self.assertEqual(run["status"], "invalid_plan")
        self.assertIn("not an earlier step", run["plan"]["issues"][0])

    async def test_llm_failure_falls_back_to_rules(self) -> None:
        run = await self.runner(planner=FakePlanner(error=TimeoutError())).start(INSTRUCTION)
        self.assertEqual(run["plan"]["source"], "rules")
        self.assertIn("TimeoutError", run["plan"]["notes"][0])
        self.assertEqual(run["status"], "awaiting_approval")

    async def test_error_agent_recovery_plan_requires_new_approval(self) -> None:
        def recover(context: dict[str, Any]) -> RecoveryDraft:
            records = context["created_records"]
            po_id = records["step 1"]["purchase_order"]
            invoice_id = records["step 4"]["invoice"]
            return RecoveryDraft(
                explanation="Only 20 of 50 units were received; receive the rest, then match.",
                plan=PlanDraft(
                    summary="Receive remaining goods and re-match",
                    steps=[
                        ReceiveGoodsStep(action="receive_goods", purchase_order=po_id),
                        MatchInvoiceStep(action="match_invoice", invoice=invoice_id),
                    ],
                ),
            )

        recovery = FakeRecovery(recover)
        runner = self.runner(planner=FakePlanner(p2p_draft()), recovery=recovery)
        run = await runner.start("full flow")
        self.assertEqual(run["plan"]["source"], "llm")
        self.assertEqual(run["plan"]["steps"][0]["parameters"]["vendor_name"], "ACME")

        failed = await runner.decide(run["run_id"], approved=True, plan_version=1)
        self.assertEqual(failed["status"], "awaiting_approval")
        self.assertEqual(failed["plan_version"], 2)
        self.assertEqual(failed["error"]["code"], "amount_exceeds_received_value")
        self.assertEqual(failed["error"]["step"], 5)
        self.assertEqual(failed["recovery"]["source"], "llm")
        self.assertEqual([r["status"] for r in failed["executed"]], ["succeeded"] * 4 + ["failed"])
        self.assertEqual(recovery.contexts[0]["error"]["details"]["suggested_action"], "await_goods_receipt")

        done = await runner.decide(run["run_id"], approved=True, plan_version=2)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["executed"][-1]["result"]["invoice"]["status"], "MATCHED")
        self.assertEqual(await self.scalar("SELECT status FROM purchase_orders"), "RECEIVED")

    async def test_error_agent_without_llm_explains_and_stops(self) -> None:
        runner = self.runner(planner=FakePlanner(p2p_draft()))
        run = await runner.start("full flow")
        failed = await runner.decide(run["run_id"], approved=True, plan_version=1)
        self.assertEqual(failed["status"], "failed")
        self.assertFalse(failed["awaiting_approval"])
        self.assertEqual(failed["recovery"]["source"], "rules")
        self.assertIn("Record the outstanding goods receipt", failed["recovery"]["explanation"])


class AgentApiTests(unittest.TestCase):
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
        app = create_app(settings)
        app.state.agent_runner = AgentRunner(
            build_agent_graph(AgentDependencies(sqlite_path=settings.sqlite_path), InMemorySaver())
        )
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_plan_approve_and_errors(self) -> None:
        created = self.client.post("/agent/runs", json={"instruction": INSTRUCTION})
        self.assertEqual(created.status_code, 201, created.text)
        run = created.json()
        self.assertEqual(run["plan"]["steps"][0]["description"], "Create a DRAFT PO for ACME: 50 × SKU-9234 @ $12.50 (total $625.00)")

        missing_flag = self.client.post(f"/agent/runs/{run['run_id']}/decision", json={"plan_version": 1})
        self.assertEqual(missing_flag.json()["error"]["code"], "validation_error")

        approved = self.client.post(
            f"/agent/runs/{run['run_id']}/decision", json={"approved": True, "plan_version": 1}
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "completed")
        self.assertEqual(self.client.get(f"/agent/runs/{run['run_id']}").json()["status"], "completed")

        self.assertEqual(self.client.get(f"/agent/runs/{'0' * 32}").json()["error"]["code"], "run_not_found")
        self.assertEqual(self.client.post("/agent/runs", json={"instruction": ""}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
