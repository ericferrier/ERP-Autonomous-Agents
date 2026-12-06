from fastapi import APIRouter, Depends, Path, Request, status

from agent.runner import AgentRunner
from app.api.responses import ERROR_RESPONSES
from app.schemas.agent import AgentDecision, AgentRunCreate, AgentRunResponse

router = APIRouter(prefix="/agent/runs", tags=["agent"], responses=ERROR_RESPONSES)

RunId = Path(pattern=r"^[0-9a-f]{32}$", description="Agent run id")


def get_agent_runner(request: Request) -> AgentRunner:
    return request.app.state.agent_runner


@router.post(
    "",
    response_model=AgentRunResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="plan_instruction",
)
async def create_run(
    body: AgentRunCreate,
    runner: AgentRunner = Depends(get_agent_runner),
) -> AgentRunResponse:
    """Plan an instruction. Nothing executes until the plan is approved."""
    return AgentRunResponse.model_validate(await runner.start(body.instruction))


@router.get("/{run_id}", response_model=AgentRunResponse, operation_id="get_agent_run")
async def get_run(
    run_id: str = RunId,
    runner: AgentRunner = Depends(get_agent_runner),
) -> AgentRunResponse:
    return AgentRunResponse.model_validate(await runner.get(run_id))


@router.post("/{run_id}/decision", response_model=AgentRunResponse, operation_id="decide_agent_plan")
async def decide(
    body: AgentDecision,
    run_id: str = RunId,
    runner: AgentRunner = Depends(get_agent_runner),
) -> AgentRunResponse:
    """Approve (execute) or reject the pending plan version.

    On a business failure the Error agent explains it and may propose a recovery
    plan, which returns the run to `awaiting_approval` with a new plan version.
    """
    return AgentRunResponse.model_validate(await runner.decide(run_id, body.approved, body.plan_version))
