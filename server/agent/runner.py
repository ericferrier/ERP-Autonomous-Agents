"""API-facing orchestration for agent runs (start, inspect, decide)."""

import asyncio
import uuid
import weakref
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from service.errors import ConflictError, NotFoundError


class AgentRunner:
    def __init__(self, graph: CompiledStateGraph) -> None:
        self._graph = graph
        # Serializes decisions per run so a plan cannot be executed twice.
        # Sufficient for the single-process dev server; use a distributed lock for multiple workers.
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    @staticmethod
    def _config(run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}}

    def _lock(self, run_id: str) -> asyncio.Lock:
        lock = self._locks.get(run_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[run_id] = lock
        return lock

    async def start(self, instruction: str) -> dict[str, Any]:
        run_id = uuid.uuid4().hex
        await self._graph.ainvoke({"run_id": run_id, "instruction": instruction}, self._config(run_id))
        return await self.get(run_id)

    async def get(self, run_id: str) -> dict[str, Any]:
        snapshot = await self._graph.aget_state(self._config(run_id))
        if not snapshot.values:
            raise NotFoundError(f"Agent run {run_id} was not found.", code="run_not_found", details={"run_id": run_id})
        return {**snapshot.values, "awaiting_approval": "approval" in snapshot.next}

    async def decide(self, run_id: str, approved: bool, plan_version: int) -> dict[str, Any]:
        async with self._lock(run_id):
            run = await self.get(run_id)
            if not run["awaiting_approval"]:
                raise ConflictError(
                    "This run is not waiting for an approval decision.",
                    code="run_not_awaiting_approval",
                    details={"run_id": run_id, "current_status": run["status"]},
                )
            if plan_version != run["plan_version"]:
                raise ConflictError(
                    "The plan changed since it was reviewed; review the current plan version.",
                    code="plan_version_mismatch",
                    details={"run_id": run_id, "current_plan_version": run["plan_version"]},
                )
            await self._graph.ainvoke(Command(resume={"approved": approved}), self._config(run_id))
        return await self.get(run_id)
