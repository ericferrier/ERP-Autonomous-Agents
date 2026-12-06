from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ErrorDetail


class AgentRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(
        min_length=1,
        max_length=1000,
        examples=["Create a PO for 50 units of SKU-9234 from vendor ACME at $12.50/unit"],
    )


class AgentDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool = Field(description="true executes the plan; false rejects it.")
    plan_version: int = Field(gt=0, description="The plan version that was reviewed.")


class PlannedStepView(BaseModel):
    number: int
    action: str
    description: str
    high_impact: bool
    parameters: dict[str, Any]


class PlanView(BaseModel):
    source: Literal["llm", "rules"]
    summary: str
    notes: list[str]
    issues: list[str]
    executable: bool
    steps: list[PlannedStepView]


class ExecutedStepView(BaseModel):
    round: int
    step: int
    action: str
    description: str
    status: Literal["succeeded", "failed"]
    result: dict[str, Any] | None = None
    error: ErrorDetail | None = None


class StepError(ErrorDetail):
    step: int
    action: str


class RecoveryView(BaseModel):
    explanation: str
    source: Literal["llm", "rules"]


class AgentRunResponse(BaseModel):
    run_id: str
    instruction: str
    status: Literal["awaiting_approval", "completed", "failed", "rejected", "invalid_plan"]
    awaiting_approval: bool
    plan_version: int
    plan: PlanView | None
    executed: list[ExecutedStepView]
    error: StepError | None
    recovery: RecoveryView | None
