"""LangGraph workflow: Planner -> human Approval -> Executor -> Error agent.

    START -> planner -> approval (interrupt) -> executor -> END
                 |            |                    |
                 v            v                    v
                END        END (rejected)     error_agent -> approval (recovery plan)
                                                     |
                                                     v
                                                    END (no safe recovery)

The plan lives in checkpointed graph state, so the client approves a plan
version but can never alter the steps that run.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from agent.executor import execute_plan
from agent.llm import PlannerModel, RecoveryModel
from agent.plan import PlanDraft, PlanSource, render_catalog, validate_plan
from agent.rules import parse_instruction, unsupported_draft
from app.db.database import connect_database
from service.vendor import Catalog, load_catalog

logger = logging.getLogger(__name__)

RunStatus = Literal["awaiting_approval", "completed", "failed", "rejected", "invalid_plan"]

NEXT_ACTION_HINTS = {
    "await_goods_receipt": "Record the outstanding goods receipt, then match the invoice again.",
    "request_corrected_invoice": "Request a corrected invoice from the vendor.",
    "match_invoice": "Match the invoice before approving it.",
}


class AgentState(TypedDict, total=False):
    run_id: str
    instruction: str
    status: RunStatus
    plan: dict[str, Any] | None
    plan_version: int
    decision: dict[str, Any] | None
    executed: list[dict[str, Any]]
    error: dict[str, Any] | None
    recovery: dict[str, Any] | None
    recovery_rounds: int


@dataclass(frozen=True)
class AgentDependencies:
    sqlite_path: Path
    planner: PlannerModel | None = None
    recovery: RecoveryModel | None = None
    max_recovery_rounds: int = 2


async def _catalog(deps: AgentDependencies) -> Catalog:
    async with connect_database(deps.sqlite_path) as database:
        return await load_catalog(database)


def build_agent_graph(
    deps: AgentDependencies,
    checkpointer: BaseCheckpointSaver,
) -> CompiledStateGraph:
    async def planner(state: AgentState) -> AgentState:
        catalog = await _catalog(deps)
        instruction = state["instruction"]
        notes: list[str] = []
        draft: PlanDraft | None = None
        source: PlanSource = "rules"

        if deps.planner is not None:
            try:
                draft = await deps.planner.draft_plan(instruction, render_catalog(catalog))
                source = "llm"
            except Exception as error:
                # Any LLM/transport/validation failure falls back to the deterministic parser.
                logger.warning("run %s: LLM planner failed (%s); using rules", state["run_id"], type(error).__name__)
                notes.append(f"LLM planner unavailable ({type(error).__name__}); used the rule-based parser.")
        else:
            notes.append("No OpenAI API key configured; used the rule-based parser.")

        if draft is None:
            draft = parse_instruction(instruction) or unsupported_draft()

        plan = validate_plan(draft, catalog, source, notes)
        logger.info(
            "run %s: planner produced %d steps (source=%s, executable=%s)",
            state["run_id"], len(plan["steps"]), source, plan["executable"],
        )
        return {
            "plan": plan,
            "plan_version": 1,
            "status": "awaiting_approval" if plan["executable"] else "invalid_plan",
            "executed": [],
            "error": None,
            "recovery": None,
            "recovery_rounds": 0,
            "decision": None,
        }

    def approval(state: AgentState) -> AgentState:
        decision = interrupt({"plan_version": state["plan_version"], "plan": state["plan"]})
        approved = decision.get("approved") is True
        logger.info("run %s: plan v%d %s", state["run_id"], state["plan_version"], "approved" if approved else "rejected")
        return {
            "decision": {"approved": approved, "plan_version": state["plan_version"]},
            "status": "awaiting_approval" if approved else "rejected",
        }

    async def executor(state: AgentState) -> AgentState:
        round_number = state.get("recovery_rounds", 0) + 1
        records, failure = await execute_plan(deps.sqlite_path, state["plan"] or {"steps": []}, round_number)
        logger.info(
            "run %s: executor round %d ran %d steps (%s)",
            state["run_id"], round_number, len(records), "failed" if failure else "succeeded",
        )
        return {
            "executed": [*state.get("executed", []), *records],
            "error": failure,
            "status": "failed" if failure else "completed",
        }

    async def error_agent(state: AgentState) -> AgentState:
        failure = state["error"] or {}
        plan = state["plan"] or {"steps": []}
        rounds = state.get("recovery_rounds", 0) + 1
        this_round = [record for record in state["executed"] if record["round"] == rounds]
        fallback = (
            f"Step {failure.get('step')} ({failure.get('action')}) failed with "
            f"{failure.get('code')}: {failure.get('message')}"
        )
        hint = NEXT_ACTION_HINTS.get((failure.get("details") or {}).get("suggested_action", ""))
        if hint:
            fallback += f" {hint}"

        if rounds > deps.max_recovery_rounds:
            return {
                "recovery": {"explanation": fallback + " Recovery limit reached.", "source": "rules"},
                "status": "failed",
            }
        if deps.recovery is None:
            return {"recovery": {"explanation": fallback, "source": "rules"}, "status": "failed"}

        catalog = await _catalog(deps)
        context = {
            "instruction": state["instruction"],
            "error": failure,
            "failed_step": next((s for s in plan["steps"] if s["number"] == failure.get("step")), None),
            "remaining_steps": [s for s in plan["steps"] if s["number"] > (failure.get("step") or 0)],
            "succeeded_steps": [
                {"step": r["step"], "description": r["description"]}
                for r in this_round
                if r["status"] == "succeeded"
            ],
            "created_records": {
                f"step {r['step']}": r.get("created", {}) for r in this_round if r.get("created")
            },
        }
        try:
            draft = await deps.recovery.draft_recovery(context, render_catalog(catalog))
        except Exception as error:
            logger.warning("run %s: LLM error agent failed (%s)", state["run_id"], type(error).__name__)
            return {"recovery": {"explanation": fallback, "source": "rules"}, "status": "failed"}

        recovery = {"explanation": draft.explanation, "source": "llm"}
        if draft.plan is None or not draft.plan.steps:
            return {"recovery": recovery, "status": "failed"}

        recovery_plan = validate_plan(draft.plan, catalog, "llm", ["Recovery plan proposed by the Error agent."])
        if not recovery_plan["executable"]:
            recovery["explanation"] += " (The proposed recovery plan was invalid: " + "; ".join(recovery_plan["issues"]) + ")"
            return {"recovery": recovery, "status": "failed"}

        logger.info("run %s: error agent proposed %d recovery steps", state["run_id"], len(recovery_plan["steps"]))
        return {
            "recovery": recovery,
            "plan": recovery_plan,
            "plan_version": state["plan_version"] + 1,
            "recovery_rounds": rounds,
            "status": "awaiting_approval",
        }

    def after_planner(state: AgentState) -> str:
        return "approval" if state["status"] == "awaiting_approval" else END

    def after_approval(state: AgentState) -> str:
        return "executor" if state["status"] != "rejected" else END

    def after_executor(state: AgentState) -> str:
        return "error_agent" if state["error"] else END

    def after_error_agent(state: AgentState) -> str:
        return "approval" if state["status"] == "awaiting_approval" else END

    graph = StateGraph(AgentState)
    graph.add_node("planner", planner)
    graph.add_node("approval", approval)
    graph.add_node("executor", executor)
    graph.add_node("error_agent", error_agent)
    graph.add_edge(START, "planner")
    graph.add_conditional_edges("planner", after_planner, ["approval", END])
    graph.add_conditional_edges("approval", after_approval, ["executor", END])
    graph.add_conditional_edges("executor", after_executor, ["error_agent", END])
    graph.add_conditional_edges("error_agent", after_error_agent, ["approval", END])
    return graph.compile(checkpointer=checkpointer)
