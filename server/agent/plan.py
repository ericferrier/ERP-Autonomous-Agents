"""Typed plan contract shared by the Planner, Executor, and Error agents.

Plans are produced by an LLM or the rule-based parser, then validated here
against the live catalog before a human can approve them.
"""

from decimal import Decimal
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from service.vendor import Catalog

PlanSource = Literal["llm", "rules"]

StepReference = Annotated[str, StringConstraints(pattern=r"^step:[1-9][0-9]*$")]
Ref = Annotated[
    int | StepReference,
    Field(
        description=(
            "A numeric id of an existing record, or 'step:N' for the record "
            "created by step N (1-based) of this plan."
        ),
    ),
]
Money = Annotated[
    Decimal,
    Field(gt=0, max_digits=12, decimal_places=2, description="US dollars, e.g. 12.50"),
]
Quantity = Annotated[int, Field(gt=0, le=1_000_000)]
Sku = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Text100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlannedLine(_Model):
    sku: Sku
    quantity: Quantity
    unit_cost: Money


class PlannedReceiptLine(_Model):
    sku: Sku
    quantity: Quantity


class CreatePurchaseOrderStep(_Model):
    """Create a DRAFT purchase order."""

    action: Literal["create_purchase_order"]
    vendor_name: Text100
    line_items: list[PlannedLine] = Field(min_length=1, max_length=50)


class SubmitPurchaseOrderStep(_Model):
    """Submit a DRAFT purchase order for fulfillment."""

    action: Literal["submit_purchase_order"]
    purchase_order: Ref


class ReceiveGoodsStep(_Model):
    """Record a goods receipt. Omit line_items to receive all remaining quantities."""

    action: Literal["receive_goods"]
    purchase_order: Ref
    received_by: Text100 = "p2p-agent"
    line_items: list[PlannedReceiptLine] | None = Field(default=None, max_length=50)


class CreateInvoiceStep(_Model):
    """Record a vendor invoice against a submitted purchase order."""

    action: Literal["create_invoice"]
    purchase_order: Ref
    invoice_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    amount: Money


class MatchInvoiceStep(_Model):
    """3-way match an invoice against received goods."""

    action: Literal["match_invoice"]
    invoice: Ref


class ApproveInvoiceStep(_Model):
    """Approve a matched invoice and post GL entries."""

    action: Literal["approve_invoice"]
    invoice: Ref


PlanStep = Annotated[
    Union[
        CreatePurchaseOrderStep,
        SubmitPurchaseOrderStep,
        ReceiveGoodsStep,
        CreateInvoiceStep,
        MatchInvoiceStep,
        ApproveInvoiceStep,
    ],
    Field(discriminator="action"),
]
STEP_ADAPTER: TypeAdapter[Any] = TypeAdapter(PlanStep)

HIGH_IMPACT_ACTIONS = frozenset({"approve_invoice"})
# The action whose created record a reference of each kind may point to.
CREATING_ACTION = {"purchase_order": "create_purchase_order", "invoice": "create_invoice"}


class PlanDraft(_Model):
    """A proposed plan. Return no steps and set unsupported_reason when the
    instruction is unsupported, ambiguous, or missing required values."""

    summary: str = Field(max_length=500, description="One-sentence summary of the plan.")
    steps: list[PlanStep] = Field(default_factory=list, max_length=10)
    unsupported_reason: str | None = Field(default=None, max_length=500)


class RecoveryDraft(_Model):
    """The Error agent's explanation and an optional corrective plan."""

    explanation: str = Field(max_length=1000)
    plan: PlanDraft | None = None


def _money(amount: Decimal) -> str:
    return f"${amount:,.2f}"


def _ref(value: int | str, label: str) -> str:
    return f"the {label} from {value.replace(':', ' ')}" if isinstance(value, str) else f"{label} #{value}"


def describe_step(step: Any) -> str:
    match step:
        case CreatePurchaseOrderStep():
            lines = ", ".join(
                f"{line.quantity} × {line.sku.upper()} @ {_money(line.unit_cost)}"
                for line in step.line_items
            )
            total = sum(line.quantity * line.unit_cost for line in step.line_items)
            return f"Create a DRAFT PO for {step.vendor_name}: {lines} (total {_money(total)})"
        case SubmitPurchaseOrderStep():
            return f"Submit {_ref(step.purchase_order, 'PO')}"
        case ReceiveGoodsStep():
            what = (
                "all remaining quantities"
                if step.line_items is None
                else ", ".join(f"{line.quantity} × {line.sku.upper()}" for line in step.line_items)
            )
            return f"Receive {what} on {_ref(step.purchase_order, 'PO')} (by {step.received_by})"
        case CreateInvoiceStep():
            return (
                f"Record invoice {step.invoice_number} for {_money(step.amount)} "
                f"against {_ref(step.purchase_order, 'PO')}"
            )
        case MatchInvoiceStep():
            return f"3-way match {_ref(step.invoice, 'invoice')}"
        case ApproveInvoiceStep():
            return f"Approve {_ref(step.invoice, 'invoice')} and post GL entries"
    raise TypeError(f"Unsupported plan step {type(step).__name__}")


def _reference_issues(number: int, field: str, value: int | str, steps: list[Any]) -> list[str]:
    if not isinstance(value, str):
        return []
    target = int(value.split(":")[1])
    if target >= number:
        return [f"Step {number}: {field} refers to {value}, which is not an earlier step."]
    expected = CREATING_ACTION[field]
    if steps[target - 1].action != expected:
        return [f"Step {number}: {field} refers to {value}, which does not run {expected}."]
    return []


def validate_plan(
    draft: PlanDraft,
    catalog: Catalog,
    source: PlanSource,
    notes: list[str],
) -> dict[str, Any]:
    """Check a draft against the catalog and normalize names; returns JSON-safe plan state."""
    steps = list(draft.steps)
    issues: list[str] = []
    if not steps:
        issues.append(draft.unsupported_reason or "The instruction did not produce any supported P2P steps.")

    for number, step in enumerate(steps, start=1):
        if isinstance(step, CreatePurchaseOrderStep):
            vendor = catalog.vendor_named(step.vendor_name)
            if vendor is None:
                issues.append(f"Step {number}: vendor {step.vendor_name!r} is not in the catalog.")
            else:
                if not vendor.is_active:
                    issues.append(f"Step {number}: vendor {vendor.name} is inactive and cannot receive new POs.")
                step = step.model_copy(update={"vendor_name": vendor.name})
            seen: set[str] = set()
            for line in step.line_items:
                code = line.sku.upper()
                if catalog.sku(code) is None:
                    issues.append(f"Step {number}: SKU {line.sku} is not in the catalog.")
                if code in seen:
                    issues.append(f"Step {number}: SKU {code} appears more than once.")
                seen.add(code)
            steps[number - 1] = step
        for field in ("purchase_order", "invoice"):
            if hasattr(step, field):
                issues.extend(_reference_issues(number, field, getattr(step, field), steps))

    return {
        "source": source,
        "summary": draft.summary,
        "notes": notes,
        "issues": issues,
        "executable": not issues,
        "steps": [
            {
                "number": number,
                "action": step.action,
                "description": describe_step(step),
                "high_impact": step.action in HIGH_IMPACT_ACTIONS,
                "parameters": step.model_dump(mode="json"),
            }
            for number, step in enumerate(steps, start=1)
        ],
    }


def render_catalog(catalog: Catalog) -> str:
    vendors = "\n".join(
        f"- {vendor.name} ({'active' if vendor.is_active else 'INACTIVE'}, {vendor.payment_terms})"
        for vendor in catalog.vendors
    )
    skus = "\n".join(f"- {sku.sku}: {sku.description}" for sku in catalog.skus)
    return f"Vendors:\n{vendors}\nSKUs:\n{skus}"
