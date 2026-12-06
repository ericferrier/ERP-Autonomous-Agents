"""Deterministic fallback planner used when the LLM is unavailable.

Supports a small, documented command syntax; anything else is reported as
unsupported rather than guessed.
"""

import re
from decimal import Decimal

from agent.plan import (
    ApproveInvoiceStep,
    CreatePurchaseOrderStep,
    MatchInvoiceStep,
    PlanDraft,
    PlannedLine,
    SubmitPurchaseOrderStep,
)

SUPPORTED_SYNTAX = (
    "Create a PO for <qty> units of <SKU> from vendor <name> at $<price>/unit [and submit it]",
    "Submit PO <id>",
    "Match invoice <id>",
    "Approve invoice <id>",
)

_CREATE = re.compile(
    r"^create (?:a |an )?(?:po|purchase order) for (?P<qty>\d+) (?:units? of )?"
    r"(?P<sku>[a-z0-9][a-z0-9-]*) from (?:vendor )?(?P<vendor>.+?) at \$?"
    r"(?P<price>\d+(?:\.\d{1,2})?)(?:\s*/\s*unit| per unit| each)?"
    r"(?P<submit>,? and submit(?: it)?)?$",
    re.IGNORECASE,
)
_SUBMIT = re.compile(r"^submit (?:po|purchase order) #?(?P<id>\d+)$", re.IGNORECASE)
_MATCH = re.compile(r"^match invoice #?(?P<id>\d+)$", re.IGNORECASE)
_APPROVE = re.compile(r"^approve invoice #?(?P<id>\d+)$", re.IGNORECASE)


def _normalize(instruction: str) -> str:
    return " ".join(instruction.strip().strip("\"'").split()).rstrip(".!")


def parse_instruction(instruction: str) -> PlanDraft | None:
    text = _normalize(instruction)

    if match := _CREATE.match(text):
        create = CreatePurchaseOrderStep(
            action="create_purchase_order",
            vendor_name=match["vendor"],
            line_items=[
                PlannedLine(
                    sku=match["sku"].upper(),
                    quantity=int(match["qty"]),
                    unit_cost=Decimal(match["price"]),
                )
            ],
        )
        steps: list = [create]
        summary = f"Create a PO for {match['qty']} × {match['sku'].upper()} from {match['vendor']}"
        if match["submit"]:
            steps.append(SubmitPurchaseOrderStep(action="submit_purchase_order", purchase_order="step:1"))
            summary += " and submit it"
        return PlanDraft(summary=summary, steps=steps)

    if match := _SUBMIT.match(text):
        po_id = int(match["id"])
        return PlanDraft(
            summary=f"Submit PO #{po_id}",
            steps=[SubmitPurchaseOrderStep(action="submit_purchase_order", purchase_order=po_id)],
        )
    if match := _MATCH.match(text):
        invoice_id = int(match["id"])
        return PlanDraft(
            summary=f"Match invoice #{invoice_id}",
            steps=[MatchInvoiceStep(action="match_invoice", invoice=invoice_id)],
        )
    if match := _APPROVE.match(text):
        invoice_id = int(match["id"])
        return PlanDraft(
            summary=f"Approve invoice #{invoice_id}",
            steps=[ApproveInvoiceStep(action="approve_invoice", invoice=invoice_id)],
        )
    return None


def unsupported_draft() -> PlanDraft:
    return PlanDraft(
        summary="Instruction not understood",
        unsupported_reason=(
            "The rule-based parser supports only: " + "; ".join(SUPPORTED_SYNTAX) + "."
        ),
    )
